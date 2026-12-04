"""Retrieve cases and validate case-content query filters under ABAC constraints.

The handlers return only cases and content visible to the acting user before applying
case-set, content, date, and configured result-limit restrictions.
"""

import datetime
from collections.abc import Callable, Iterable
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from gen_epix.casedb.domain import command, enum, exc, model
from gen_epix.casedb.domain.policy import BaseCaseAbacPolicy
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import (
    CompositeFilter,
    EqualsBooleanFilter,
    EqualsUuidFilter,
    ExistsFilter,
    Filter,
    NoFilter,
    StringSetFilter,
    UuidSetFilter,
)


def case_service_retrieve_cases_by_query(
    self: BaseCaseService, cmd: command.RetrieveCasesByQueryCommand
) -> model.CaseQueryResult:
    """Retrieve case IDs for a query after ABAC, set, and content filtering.

    The command currently targets one case type and may include case-set and
    column-content filters. Access checks and content filtering are applied before
    query matching, then case IDs are limited by the configured maximum. Filter keys
    are normalized from strings to UUIDs in place.

    Args:
        self: Case service handling the query.
        cmd: Query command containing case-type, set, date, and content restrictions.

    Returns:
        Matching accessible case IDs and a result-limit indicator.

    Raises:
        NotImplementedError: If an explicitly empty case-set selection is supplied.
        UnauthorizedAuthError: If the user cannot read the case type or a requested
            case set.
        InvalidArgumentsError: If filter columns, members, or types are invalid.
    """
    # TODO: This is an inefficient call first loading all cases, then filtering them and then keeping only the ids. To be replaced by optimized query.
    user, repository = self._get_user_and_repository(cmd)
    assert isinstance(user, model.User) and user.id is not None
    case_query = cmd.case_query
    case_set_ids = case_query.case_set_ids
    case_type_id = case_query.case_type_id
    datetime_range_filter = case_query.datetime_range_filter

    # Special case: zero case_set_ids or zero case_type_ids (None equals all)
    # TODO: return empty CaseQueryResult instead of empty list
    if case_set_ids is not None and len(case_set_ids) == 0:
        raise NotImplementedError("To be implemented")

    # @ABAC: get case abac
    case_abac = BaseCaseAbacPolicy.get_case_abac_from_command(cmd)
    assert case_abac is not None
    has_case_read = case_abac.get_combinations_with_access_right(
        enum.CaseRight.READ_CASE
    )
    if case_type_id not in has_case_read and not case_abac.is_full_access:
        raise exc.UnauthorizedAuthError(
            "e9a598d2", f"Unauthorized CaseType: {case_type_id}"
        )

    with repository.uow() as uow:
        case_type: model.CaseType = self.repository.crud(
            uow,
            user.id,
            model.CaseType,
            CrudOperation.READ_ONE,
            obj_ids=case_type_id,
        )
        max_n_cases = (
            case_type.props.read_max_n_cases
            if case_type.props.read_max_n_cases > 0
            else self._default_props.read_max_n_cases
        )
        if case_set_ids:
            # @ABAC: Verify any access to all given case sets if applicable
            _verify_case_set_access(
                self, user, case_set_ids, case_type_id, case_abac, uow
            )
        if case_query.filter:
            # @ABAC: Verify validity of filter
            ref_cols = _verify_filter_validity(self, user, case_query, uow)
        else:
            ref_cols = []

        # @ABAC: Retrieve all cases with read access, and content filtered on Col read access
        cases, is_max_results_exceeded = self._retrieve_cases_with_content_right(
            uow,
            user.id,
            case_abac,
            # user_case_access,
            enum.CaseRight.READ_CASE,
            cast(UUID, case_type.id),
            case_ids=None,
            datetime_range_filter=datetime_range_filter,
            filter_content=True,
            # Disable the helper's early max results limit if case_set_ids and filters are applied, since we need to apply it after filtering by case sets and filters, which happens after retrieving the cases
            # TODO: this may introduce a performance issue since all cases are retrieved before applying the max results limit; potentially this can be optimized partially by filtering on accessible cases at the repository level, as a result of which a limit and offset can be applied, which in turn allows iteratively querying up to the maximum allowed results rather than reading all cases
            apply_max_n_cases=False,
        )

        # Filter cases by case sets
        if case_set_ids:
            case_case_sets = self._retrieve_case_case_sets_map(uow, user.id)
            cases = [
                x
                for x in cases
                if x.id in case_case_sets
                and case_case_sets[x.id].intersection(case_set_ids)  # type: ignore[arg-type]
            ]

        # Filter cases by filters
        if case_query.filter:
            filter_mapping_functions = _get_map_functions_for_filters(
                ref_cols, case_query.filter.filters
            )
            cases = [
                x
                for x, y in zip(
                    cases,
                    case_query.filter.match_rows(
                        (x.content for x in cases),
                        map_fn=filter_mapping_functions,  # type: ignore[misc]
                    ),
                )
                if y
            ]

        # Apply max results limit
        is_max_results_exceeded = len(cases) > max_n_cases if max_n_cases > 0 else False
        if is_max_results_exceeded:
            cases = cases[:max_n_cases]

    return model.CaseQueryResult(
        case_query=case_query,
        case_ids=[x.id for x in cases],  # type: ignore[misc]
        is_max_results_exceeded=is_max_results_exceeded,
    )


def case_service_retrieve_case_omopdb_cohort_traces_by_case_type(
    self: BaseCaseService,
    cmd: command.RetrieveCaseOmopdbCohortTracesByCaseTypeCommand,
) -> list[model.CaseOmopdbCohortTrace]:
    """Return the omopdb cohort traces of all cases of one case type.

    When include_missing is true, cases without an omopdb cohort trace are
    mapped to the NULL_ID placeholder pair.
    """
    user, repository = self._get_user_and_repository(cmd)
    assert isinstance(user, model.User) and user.id is not None

    case_type_filter = UuidSetFilter(
        key="case_type_id", members=frozenset({cmd.case_type_id})
    )
    case_omopdb_cohort_traces: list[model.CaseOmopdbCohortTrace] = []
    with repository.uow() as uow:
        row_iter = list(
            self.repository.read_fields(
                uow=uow,
                user_id=user.id,
                model_class=model.Case,
                field_names=["id", "omopdb_cohort_trace"],
                filter=case_type_filter,
            )
        )
        for row in row_iter:
            cohort_trace = row[1]
            if not cohort_trace:
                if cmd.include_missing:
                    cohort_trace = {NULL_ID: NULL_ID}
                else:
                    continue
            case_omopdb_cohort_traces.extend(
                [
                    model.CaseOmopdbCohortTrace(
                        case_id=row[0], cohort_id=x, cohort_definition_id=y
                    )
                    for x, y in cohort_trace.items()
                ]
            )

    return case_omopdb_cohort_traces


def _verify_filter_validity(
    self: BaseCaseService,
    user: model.User,
    case_query: model.CaseQuery,
    uow: BaseUnitOfWork,
) -> list[model.RefCol | None]:
    """Normalize and validate content-filter keys and members.

    Args:
        self: Case service used for metadata retrieval.
        user: User whose command context is used for retrieval.
        case_query: Query whose filter keys are converted to UUIDs in place.
        uow: Active unit of work for metadata reads.

    Returns:
        Reference columns corresponding to filter order.
    """
    assert case_query.filter is not None
    case_query.filter.set_keys(lambda x: UUID(x) if isinstance(x, str) else x)
    cols = _verify_case_filter(self, uow, user, case_query.filter)
    return cols


def _verify_case_set_access(
    self: BaseCaseService,
    user: model.User,
    case_set_ids: set[UUID],
    case_type_id: UUID,
    case_abac: model.CaseAbac,
    uow: BaseUnitOfWork,
) -> None:
    """Ensure the user can read or write every requested case set.

    Args:
        self: Case service used for access-filtered retrieval.
        user: User whose case-set rights are checked.
        case_set_ids: Requested case-set identifiers.
        case_type_id: Required case type of the requested sets.
        case_abac: Case access metadata used for retrieval.
        uow: Active unit of work for access checks.

    Raises:
        UnauthorizedAuthError: If any requested case set is inaccessible.
    """
    case_sets = self._retrieve_case_sets_with_content_right(
        uow,
        user.id,  # type: ignore[arg-type]
        self.app.pdp,  # type: ignore[arg-type]
        case_abac,
        # user_case_access
        enum.CaseRight.READ_CASE_SET,
        case_type_id=case_type_id,
    ) + self._retrieve_case_sets_with_content_right(
        uow,
        user.id,  # type: ignore[arg-type]
        self.app.pdp,  # type: ignore[arg-type]
        case_abac,
        # user_case_access
        enum.CaseRight.WRITE_CASE_SET,
        case_type_id=case_type_id,
    )
    unauthorized_case_set_ids = case_set_ids - {x.id for x in case_sets}
    if unauthorized_case_set_ids:
        unauthorized_case_set_ids_str = ", ".join(
            [str(x) for x in unauthorized_case_set_ids]
        )
        raise exc.UnauthorizedAuthError(
            "cd11372a", f"Unauthorized case sets: {unauthorized_case_set_ids_str}"
        )


def case_service_retrieve_cases_by_id(
    self: BaseCaseService,
    cmd: command.RetrieveCasesByIdCommand,
) -> list[model.Case]:
    """Retrieve access-filtered cases by ID subject to case-type result limits.

    Args:
        self: Case service handling the retrieval.
        cmd: Command containing case type and requested identifiers.

    Returns:
        Accessible cases, truncated to the configured case-type limit.

    Raises:
        InvalidArgumentsError: If the case type is invalid or invalid-ID handling is
            unsupported.
        UnauthorizedAuthError: If requested cases are inaccessible and raising is
            configured.
    """
    case_type_id = cmd.case_type_id
    case_ids = cmd.case_ids
    user, repository = self._get_user_and_repository(cmd)
    assert isinstance(user, model.User) and user.id is not None
    if not case_ids:
        return []
    # @ABAC: get case abac
    case_abac = BaseCaseAbacPolicy.get_case_abac_from_command(cmd)
    assert case_abac is not None

    with repository.uow() as uow:
        cases, is_max_results_exceeded = self._retrieve_cases_with_content_right(
            uow,
            user.id,
            case_abac,
            enum.CaseRight.READ_CASE,
            case_type_id,
            case_ids=case_ids,
            filter_content=True,
        )
        if not cases:
            return []

        case_types: list[model.CaseType] = self.repository.crud(
            uow,
            user.id,
            model.CaseType,
            CrudOperation.READ_SOME,
            obj_ids=[case_type_id],
        )
        if not case_types:
            raise exc.InvalidArgumentsError(
                "06f5019f", f"Invalid CaseType ID: {case_type_id}"
            )
        case_type = case_types[0]

        # Apply max results limit
        _raw = case_type.props.read_max_n_cases
        max_n_cases = _raw if _raw > 0 else self._default_props.read_max_n_cases
        if max_n_cases > 0 and len(cases) > max_n_cases:
            cases = cases[:max_n_cases]

    return cases


def _verify_case_filter(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    user: model.User,
    composite_filter: CompositeFilter,
) -> list[model.RefCol | None]:
    """Resolve filter metadata and validate concept and region members.

    Args:
        self: Case service used for metadata retrieval.
        uow: Active unit of work for column reads.
        user: User associated with reference-data commands.
        composite_filter: Content filter to validate.

    Returns:
        Reference columns in the same order as filter columns.

    Raises:
        InvalidArgumentsError: If a set-backed column uses a non-string-set filter or
            contains a member outside its configured domain.
    """
    concept_valid_values: dict[UUID, set[str]] = {}
    region_valid_values: dict[UUID, set[str]] = {}

    def _verify_filters(filters: Iterable[Filter]) -> list[model.RefCol | None]:
        """Validate child filters recursively and return leaf metadata in order."""
        filters = list(filters)
        filter_metadata = _get_filter_column_metadata(self, uow, user, filters)
        ref_cols: list[model.RefCol | None] = []
        for child_filter, (col, ref_col) in zip(filters, filter_metadata):
            if isinstance(child_filter, CompositeFilter):
                ref_cols.extend(_verify_filters(child_filter.filters))
                continue
            ref_cols.append(ref_col)
            if isinstance(child_filter, NoFilter):
                continue
            assert col is not None and ref_col is not None
            if ref_col.concept_set_id or ref_col.region_set_id:
                if isinstance(child_filter, StringSetFilter):
                    validate_concept_or_region(
                        self,
                        user,
                        child_filter,
                        concept_valid_values,
                        region_valid_values,
                        col,
                        ref_col,
                    )
                elif not isinstance(child_filter, ExistsFilter):
                    raise exc.InvalidArgumentsError(
                        "290ab290",
                        f"Column {col.id}: invalid filter type: {child_filter.__class__.__name__}",
                    )
        return ref_cols

    return _verify_filters(composite_filter.filters)


def _get_filter_column_metadata(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    user: model.User,
    filters: Iterable[Filter],
) -> list[tuple[model.Col | None, model.RefCol | None]]:
    """Fetch unique column metadata and align it with the original filters."""
    filters = list(filters)
    filter_col_ids = [
        cast(UUID, child_filter.key)
        for child_filter in filters
        if not isinstance(child_filter, (NoFilter, CompositeFilter))
    ]
    unique_filter_col_ids = list(dict.fromkeys(filter_col_ids))
    filter_cols: list[model.Col] = self.repository.crud(
        uow,
        user.id,
        model.Col,
        CrudOperation.READ_SOME,
        obj_ids=unique_filter_col_ids,
    )
    filter_cols_map = {cast(UUID, col.id): col for col in filter_cols}
    ref_col_ids = list(dict.fromkeys(col.ref_col_id for col in filter_cols))
    ref_cols: list[model.RefCol] = self.repository.crud(
        uow,
        user.id,
        model.RefCol,
        CrudOperation.READ_SOME,
        obj_ids=ref_col_ids,
    )
    ref_cols_map = {ref_col.id: ref_col for ref_col in ref_cols}
    return [
        (
            (None, None)
            if isinstance(child_filter, (NoFilter, CompositeFilter))
            else (
                filter_cols_map[cast(UUID, child_filter.key)],
                ref_cols_map[filter_cols_map[cast(UUID, child_filter.key)].ref_col_id],
            )
        )
        for child_filter in filters
    ]


def validate_concept_or_region(
    self: BaseCaseService,
    user: model.User,
    stringset_filter: StringSetFilter,
    concept_valid_values: dict[UUID, set[str]],
    region_valid_values: dict[UUID, set[str]],
    col: model.Col,
    ref_col: model.RefCol,
) -> None:
    """Validate a StringSet filter against the ref column's concept or region set."""
    valid_values = None
    if ref_col.concept_set_id is not None:
        # Get valid region set values
        valid_values = _get_valid_concepts(self, user, concept_valid_values, ref_col)
    elif ref_col.region_set_id is not None:
        # Get valid region set values
        valid_values = _get_valid_region_values(
            self, user, region_valid_values, ref_col
        )
        # Handle invalid values
    if valid_values is not None:
        _validate_filter_members(stringset_filter, col, valid_values)


def _validate_filter_members(
    stringset_filter: StringSetFilter,
    col: model.Col,
    valid_values: set[str],
) -> None:
    """Require every string-set filter member to belong to a valid domain.

    Args:
        stringset_filter: Filter whose members are validated case-insensitively.
        col: Column used to identify an invalid filter in the error.
        valid_values: Lowercase valid values for the column domain.

    Raises:
        InvalidArgumentsError: If any filter member is outside the valid domain.
    """
    invalid_values = [
        str(x) for x in stringset_filter.members if str(x).lower() not in valid_values
    ]
    if len(invalid_values):
        invalid_values_str = ", ".join(invalid_values)
        raise exc.InvalidArgumentsError(
            "b8527ecb",
            f"Column {col.id}: invalid {stringset_filter.__class__.__name__} filter members: {invalid_values_str}",
        )


def _get_valid_region_values(
    self: BaseCaseService,
    user: model.User,
    region_valid_values: dict[UUID, set[str]],
    ref_col: model.RefCol,
) -> set[str]:
    """Load and cache valid region IDs for a ref column's region set."""
    if ref_col.region_set_id not in region_valid_values:
        regions: list[model.Region] = self.app.handle(
            command.RegionCrudCommand(
                user=user,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="region_set_id",
                    members=frozenset({ref_col.region_set_id}),  # type: ignore[arg-type]
                ),
            )
        )
        assert isinstance(regions, list)
        region_valid_values[ref_col.region_set_id] = {
            str(x.id).lower() for x in regions
        }  # type: ignore[index]
    valid_values = region_valid_values[ref_col.region_set_id]  # type: ignore[index]
    return valid_values


def _get_valid_concepts(
    self: BaseCaseService,
    user: model.User,
    concept_valid_values: dict[UUID, set[str]],
    ref_col: model.RefCol,
) -> set[str]:
    """Load and cache valid concept IDs for a ref column's concept set."""
    if ref_col.concept_set_id not in concept_valid_values:
        concepts: list[model.Concept] = self.app.handle(
            command.ConceptCrudCommand(
                user=user,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="concept_set_id",
                    members=frozenset({ref_col.concept_set_id}),  # type: ignore[arg-type]
                ),
            )
        )
        concept_valid_values[ref_col.concept_set_id] = {
            str(x.id).lower() for x in concepts
        }  # type: ignore[index]
    return concept_valid_values[ref_col.concept_set_id]  # type: ignore[index]


def _get_map_functions_for_filters(
    ref_cols: Iterable[model.RefCol | None],
    filters: Iterable[Filter],
) -> list[Any]:
    """Build a nested value-normalization map aligned with the filter tree."""
    ref_col_iter = iter(ref_cols)

    def _build_map_functions(filters: Iterable[Filter]) -> list[Any]:
        """Build mappings recursively, consuming metadata in leaf order."""
        map_fns: list[Any] = []
        for child_filter in filters:
            if isinstance(child_filter, CompositeFilter):
                map_fns.append(_build_map_functions(child_filter.filters))
                continue
            ref_col = next(ref_col_iter)
            if isinstance(child_filter, NoFilter):
                map_fns.append(lambda value: value)
                continue
            assert ref_col is not None
            child_map_fns: list[Callable[[Any], Any]] = []
            _get_map_function_for_col(child_map_fns, ref_col, child_filter)
            map_fns.append(child_map_fns[0])
        return map_fns

    return _build_map_functions(filters)


def _get_map_function_for_col(
    map_fns: list[Callable[[Any], Any]],
    ref_col: model.RefCol,
    child_filter: Filter,
) -> None:
    """Append a value converter for one filter column type.

    Args:
        map_fns: Converter list to mutate in place.
        ref_col: Reference column determining conversion behavior.

    Raises:
        InvalidArgumentsError: If the column type has no supported converter.
    """
    mapping: dict[enum.ColType, Callable[[Any], Any]] = {
        enum.ColType.TIME_DAY: lambda x: (
            datetime.date.fromisoformat(x) if isinstance(x, str) else x
        ),
        enum.ColType.DECIMAL_0: lambda x: int(x) if isinstance(x, str) else x,
        enum.ColType.GEO_LATLON: lambda x: (
            (float(x.split(",")[0]), float(x.split(",")[1]))
            if isinstance(x, str)
            else x
        ),
    }
    if isinstance(child_filter, (EqualsUuidFilter, UuidSetFilter)):
        map_fns.append(lambda value: UUID(value) if isinstance(value, str) else value)
    elif isinstance(child_filter, EqualsBooleanFilter):

        def _map_boolean(value: Any) -> Any:
            if value is None or isinstance(value, bool):
                return value
            if isinstance(value, str):
                normalized = value.strip().casefold()
                if normalized == "true":
                    return True
                if normalized == "false":
                    return False
            raise ValueError(f"Invalid boolean case content: {value!r}")

        map_fns.append(_map_boolean)
    elif ref_col.col_type in mapping:
        map_fns.append(mapping[ref_col.col_type])
    elif ref_col.col_type in enum.ColTypeSet.COL_TYPES_STR_LIKE.value:
        map_fns.append(lambda x: x if isinstance(x, str) else str(x))
    elif ref_col.col_type in enum.ColTypeSet.NUMBER.value - {enum.ColType.DECIMAL_0}:
        map_fns.append(lambda x: Decimal(x) if isinstance(x, str) else x)
    else:
        raise exc.InvalidArgumentsError(
            "ab68605a", f"Unsupported column type: {ref_col.col_type}"
        )
