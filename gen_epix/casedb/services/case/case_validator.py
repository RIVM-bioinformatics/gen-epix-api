"""Validate and normalize uploaded case content against case-type metadata.

The module exposes :class:`CaseValidator`, which loads reference metadata through
the case application and updates batch validation results and case values in place.
"""

import re
from collections.abc import Callable, Mapping
from decimal import Decimal, InvalidOperation
from functools import partial
from itertools import combinations
from typing import Any, ClassVar, NoReturn, cast
from uuid import UUID

from gen_epix.casedb.domain import command, enum, model
from gen_epix.casedb.domain.enum import (
    ColType,
    ColTypeSet,
    ConceptRelationType,
    RegionRelationType,
    Unit,
)
from gen_epix.casedb.domain.model.case.upload import CaseBatchUploadResult
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.casedb.services.case.case_date import (
    case_service_get_case_date_col_mappers_from_cols,
)
from gen_epix.commondb.domain.enum import DataIssueType
from gen_epix.commondb.domain.literal import (
    DECIMAL_PATTERN,
    ISODATE_PATTERN,
    TIME_DAY_PATTERN,
    TIME_MONTH_PATTERN,
    TIME_QUARTER_PATTERN,
    TIME_WEEK_PATTERN,
    TIME_YEAR_PATTERN,
)
from gen_epix.fastapp import CrudOperation
from gen_epix.fastapp.enum import OnException
from gen_epix.filter import UuidSetFilter
from gen_epix.filter.composite import CompositeFilter
from gen_epix.filter.enum import LogicalOperator
from gen_epix.transform.adapter import ObjectAdapter
from gen_epix.transform.enum import (
    IntervalTransformStrategy,
    TimeUnit,
    TimeUnitTransformStrategy,
)
from gen_epix.transform.transformers import IntervalTransformer
from gen_epix.transform.transformers.interval import IntervalToIntervalTransformer
from gen_epix.transform.transformers.iso_time import IsoTimeTransformer
from gen_epix.util import map_paired_elements


class CaseValidator:
    """Encapsulates validation and transformation of uploaded case content.

    The validator resolves concept, region, organization, interval, and regular
    expression metadata during initialization. Validation mutates batch result
    content, issue lists, and derived case dates in place. These mutations are not
    rolled back when a later validation step raises an exception.

    Attributes:
        case_service: Service used to retrieve reference metadata.
        complete_case_type: Complete metadata defining valid case content.
        user_id: Identifier of the user for whom validation is performed.
        concept_value_maps: Normalized concept lookup values by concept set.
        region_value_maps: Normalized region lookup values by region set.
        organization_value_map: Normalized organization lookup values.
    """

    @staticmethod
    def _transform_regex_value(value: str | None, pattern: re.Pattern[str]) -> Any:
        """Return a matching value or the invalid-value sentinel."""
        return value if value is None or pattern.match(value) else NoReturn

    @staticmethod
    def _transform_mapped_value(value: str | None, value_map: Mapping[str, Any]) -> Any:
        """Look up a value case-insensitively or return its invalid-value sentinel."""
        return value_map.get(value.lower(), NoReturn) if value else None

    @staticmethod
    def _transform_identity_value(value: str | None) -> str | None:
        """Return a value unchanged when its column type has no transformer."""
        return value

    N_DECIMALS: ClassVar[dict[ColType, int]] = {
        ColType.DECIMAL_0: 0,
        ColType.DECIMAL_1: 1,
        ColType.DECIMAL_2: 2,
        ColType.DECIMAL_3: 3,
        ColType.DECIMAL_4: 4,
        ColType.DECIMAL_5: 5,
        ColType.DECIMAL_6: 6,
    }

    TIME_MATCHERS: ClassVar[dict[ColType, Callable]] = {
        ColType.TIME_YEAR: lambda x: (
            x if x is None or TIME_YEAR_PATTERN.match(x) else NoReturn
        ),
        ColType.TIME_QUARTER: lambda x: (
            x if x is None or TIME_QUARTER_PATTERN.match(x) else NoReturn
        ),
        ColType.TIME_MONTH: lambda x: (
            x if x is None or TIME_MONTH_PATTERN.match(x) else NoReturn
        ),
        ColType.TIME_WEEK: lambda x: (
            x if x is None or TIME_WEEK_PATTERN.match(x) else NoReturn
        ),
        ColType.TIME_DAY: lambda x: (
            x if x is None or TIME_DAY_PATTERN.match(x) else NoReturn
        ),
    }
    # Multipliers (from, to) for unit conversions
    UNIT_PAIR_MULTIPLIER_MAP: ClassVar[dict[tuple[Unit, Unit], float]] = {
        (Unit.YEAR, Unit.QUARTER): 4.0,
        (Unit.YEAR, Unit.MONTH): 12.0,
        (Unit.YEAR, Unit.WEEK): 365.25 / 7.0,
        (Unit.YEAR, Unit.DAY): 365.25,
        (Unit.QUARTER, Unit.YEAR): 1.0 / 4.0,
        (Unit.QUARTER, Unit.MONTH): 3.0,
        (Unit.QUARTER, Unit.WEEK): 365.25 / (4.0 * 7.0),
        (Unit.QUARTER, Unit.DAY): 365.25 / 4.0,
        (Unit.MONTH, Unit.YEAR): 1.0 / 12.0,
        (Unit.MONTH, Unit.QUARTER): 1.0 / 3.0,
        (Unit.MONTH, Unit.WEEK): 365.25 / (12.0 * 7.0),
        (Unit.MONTH, Unit.DAY): 365.25 / 12.0,
        (Unit.WEEK, Unit.YEAR): 7.0 / 365.25,
        (Unit.WEEK, Unit.QUARTER): (4.0 * 7.0) / 365.25,
        (Unit.WEEK, Unit.MONTH): (12.0 * 7.0) / 365.25,
        (Unit.WEEK, Unit.DAY): 7.0,
        (Unit.DAY, Unit.YEAR): 1.0 / 365.25,
        (Unit.DAY, Unit.QUARTER): 4.0 / 365.25,
        (Unit.DAY, Unit.MONTH): 12.0 / 365.25,
        (Unit.DAY, Unit.WEEK): 1.0 / 7.0,
    }
    COL_TYPE_TO_TIME_UNIT: ClassVar[dict[ColType, TimeUnit]] = {
        ColType.TIME_YEAR: TimeUnit.YEAR,
        ColType.TIME_QUARTER: TimeUnit.QUARTER,
        ColType.TIME_MONTH: TimeUnit.MONTH,
        ColType.TIME_WEEK: TimeUnit.WEEK,
        ColType.TIME_DAY: TimeUnit.DAY,
    }

    @staticmethod
    def _transform_decimal(value: str | None, n_decimals: int) -> str | None | NoReturn:
        """Normalize a decimal string or return the invalid-value sentinel.

        Args:
            value: Decimal text to normalize, or ``None``.
            n_decimals: Number of decimal places to retain.

        Returns:
            The rounded decimal text, ``None``, or ``NoReturn`` for invalid text.
        """
        if value is None:
            return None
        if DECIMAL_PATTERN.match(value) is None:
            return NoReturn
        try:
            num_value = round(Decimal(value), n_decimals)
            return str(num_value)
        except (ValueError, InvalidOperation):
            return NoReturn

    def __init__(
        self,
        case_service: BaseCaseService,
        complete_case_type: model.CompleteCaseType,
        user_id: UUID,
    ):
        """Initialize the validator and retrieve its reference metadata.

        Args:
            case_service: Service used to dispatch metadata retrieval commands.
            complete_case_type: Complete case-type metadata used for validation.
            user_id: Identifier of the user for whom content is validated.

        Raises:
            ValueError: If interval concepts lack required boundary metadata.
        """
        self.case_service = case_service
        self.complete_case_type = complete_case_type
        self.user_id = user_id
        # Unique concept and region sets across the complete CaseType
        self.concept_set_ids: set[UUID] = set()
        self.interval_concept_set_ids: set[UUID] = set()
        self.region_set_ids: set[UUID] = set()
        # dict[concept_set_id, dict[lower(str(concept_id)|abbrevation|name), concept_id]]
        self.concept_value_maps: dict[UUID, dict[str, str]] = {}
        # dict[(from_concept_set_id, to_concept_set_id), dict[from_concept_id, to_concept_id]]
        self.concept_relation_maps: dict[tuple[UUID, UUID], dict[str, str]] = {}
        # dict[to_concept_set_id, IntervalTransformer]
        self.interval_transformers: dict[UUID, IntervalTransformer] = {}
        # dict[ref_col_id, pattern_matcher]
        self.regex_patterns: dict[UUID, re.Pattern] = {}
        # dict[region_set_id, dict[lower(str(region_id)|code|name), region_id]]
        self.region_value_maps: dict[UUID, dict[str, str]] = {}
        # dict[(from_region_set_id, to_region_set_id), dict[from_region_id, to_region_id]]
        self.region_relation_maps: dict[tuple[UUID, UUID], dict[str, str]] = {}
        # dict[from_region_id, to_region_id] - flattened mapping across all region sets
        self.region_contained_in: dict[UUID, UUID] = {}
        # dict[region_id, region_object] - for looking up region details
        self.regions: dict[UUID, model.Region] = {}
        # dict[lower(str(organization_id)|name|code), concept_id]
        self.organization_value_map: dict[str, str] = {}

        self._init_metadata()

    def validate_and_transform(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> model.CaseBatchUploadResult:
        """Validate and transform the cases in a batch upload command.

        Where applicable, individual values are transformed from synonymous values to
        standard values, and combinations of values are transformed based on defined
        relations.

        The method mutates and returns ``batch_result``. It updates validated content
        and issue lists in place and may update uploaded cases' derived case dates.
        Mutations completed before an exception are not rolled back.

        Args:
            cmd: Upload command containing original case content.
            batch_result: Existing per-case validation results to update.

        Returns:
            The same batch result instance after validation and transformation.

        Raises:
            ValueError: If the command and validator use different case types.
            AssertionError: If an internal transformed value violates an invariant.
            NotImplementedError: If a numeric unit pair has no conversion multiplier.
        """
        contents, updated_contents, data_issues_list = self._get_content_references(
            cmd, batch_result
        )
        self.validate_unknown_columns(contents, data_issues_list)
        self.transform_individual_values(contents, updated_contents, data_issues_list)
        self.transform_value_pairs(contents, updated_contents, data_issues_list)
        self.calculate_case_date(cmd, batch_result, updated_contents)

        return batch_result

    def _get_content_references(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> tuple[
        list[dict[UUID, str | None] | None],
        list[dict[UUID, str | None] | None],
        list[list[model.CaseDataIssue] | None],
    ]:
        """Return mutable content and issue-list references for all batch cases.

        The returned dictionaries and lists alias the command and batch result. Changes
        through them therefore mutate those input objects in place.

        Args:
            cmd: Upload command containing original cases.
            batch_result: Validation result containing mutable per-case state.

        Returns:
            Original content, validated content, and issue-list references in matching
            case order.

        Raises:
            ValueError: If the command and validator use different case types.
        """
        if cmd.case_type_id != self.complete_case_type.id:
            raise ValueError("Cases are not for the correct CaseType")

        # Get contents, updated_contents and data_issues_list references
        contents = [
            None if x.case is None else x.case.content for x in cmd.case_batch.cases
        ]
        updated_contents = [
            None if x is None else x.validated_content for x in batch_result.cases
        ]
        data_issues_list = [
            None if x is None else x.data_issues for x in batch_result.cases
        ]

        return contents, updated_contents, data_issues_list

    def validate_unknown_columns(
        self,
        contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
    ) -> None:
        """Append issues for unknown columns without removing their content.

        Args:
            contents: Original case content dictionaries in batch order.
            data_issues_list: Issue lists to mutate in the same order.
        """
        for content, data_issues in zip(contents, data_issues_list):
            if content is None:
                continue
            assert data_issues is not None
            # @ABAC: use CompleteCaseType to determine allowed Cols
            invalid_col_ids = set(content.keys()) - set(
                self.complete_case_type.cols.keys()
            )
            for col_id in invalid_col_ids:
                data_issues.append(
                    model.CaseDataIssue(
                        original_value=content[col_id],
                        updated_value=None,
                        data_issue_type=DataIssueType.INVALID,
                        code="ef8e4d6d",
                        message=f"Unknown column: {col_id}",
                        col_id=col_id,
                    )
                )

    def transform_individual_values(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
    ) -> None:
        """Normalize individual values into validated content in place.

        Invalid values produce issues and are omitted from validated content. Changed
        values produce transformation issues. Earlier updates remain if a later value
        violates an asserted invariant.

        Args:
            contents: Original case content dictionaries in batch order.
            updated_contents: Validated content dictionaries to mutate.
            data_issues_list: Issue lists to append to in the same order.

        Raises:
            AssertionError: If aligned result state is missing or a transformation
                unexpectedly produces ``None`` from a non-``None`` value.
        """
        # @ABAC: use CompleteCaseType to loop over allowed Cols
        for col in self.complete_case_type.cols.values():
            col_id = col.id
            assert col_id is not None
            ref_col = self.complete_case_type.ref_cols[col.ref_col_id]
            transform_fn, code, msg_template = self._get_individual_value_transformer(
                ref_col
            )
            self._transform_column_values(
                col_id,
                transform_fn,
                code,
                msg_template,
                contents,
                updated_contents,
                data_issues_list,
            )

    def _get_individual_value_transformer(
        self, ref_col: model.RefCol
    ) -> tuple[Callable, str, str]:
        """Select the value transformer and issue metadata for a reference column.

        Args:
            ref_col: The reference column for which to select the transformer.

        Returns:
            A tuple containing the transformation function, issue code, and message template.
        """
        msg_template = (
            "{orig_value} is not a valid " + ref_col.col_type.value + " value"
        )
        transform_fn: Callable[[str | None], Any]
        if ref_col.col_type == ColType.REGULAR_LANGUAGE:
            assert ref_col.id is not None
            pattern = self.regex_patterns[ref_col.id]
            transform_fn = partial(self._transform_regex_value, pattern=pattern)
            code = "b1c4e5f6"
            msg_template = "{orig_value} does not match regex"
        elif ref_col.col_type in ColTypeSet.STRING_SET.value:
            concept_set_id = ref_col.concept_set_id
            assert concept_set_id is not None
            concept_value_map = self.concept_value_maps[concept_set_id]
            transform_fn = partial(
                self._transform_mapped_value, value_map=concept_value_map
            )
            code = "c2d5f6a7"
            msg_template = "{orig_value} cannot be mapped to concept"
        elif ref_col.col_type in ColTypeSet.HAS_REGION_SET.value:
            assert ref_col.region_set_id
            region_value_map = self.region_value_maps[ref_col.region_set_id]
            transform_fn = partial(
                self._transform_mapped_value, value_map=region_value_map
            )
            code = "d3e9f1a8"
            msg_template = "{orig_value} cannot be mapped to region"
        elif ref_col.col_type in ColTypeSet.TIME.value:
            transform_fn = self.TIME_MATCHERS[ref_col.col_type]
            code = "e4f1a2b9"
        elif ref_col.col_type in ColTypeSet.NUMBER.value:
            n_decimals = self.N_DECIMALS[ref_col.col_type]
            code = "f5a2b3c0"
            transform_fn = partial(
                CaseValidator._transform_decimal, n_decimals=n_decimals
            )
        elif ref_col.col_type == ColType.ORGANIZATION:
            organization_value_map = self.organization_value_map
            transform_fn = partial(
                self._transform_mapped_value, value_map=organization_value_map
            )
            code = "a6b1c2d3"
            msg_template = "{orig_value} cannot be mapped to organization"
        else:
            # TODO: transform any other col_types
            code = "8f7a2d1b"
            transform_fn = self._transform_identity_value
        return transform_fn, code, msg_template

    def _transform_column_values(
        self,
        col_id: UUID,
        transform_fn: Callable,
        code: str,
        msg_template: str,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
    ) -> None:
        """Apply a selected transformer to each uploaded value for one column."""
        for content, updated_content, data_issues in zip(
            contents, updated_contents, data_issues_list
        ):
            if content is None:
                continue
            assert updated_content is not None
            assert data_issues is not None
            if col_id not in content:
                continue
            # Update value
            self._transform_individual_value(
                content,
                updated_content,
                data_issues,
                col_id,
                transform_fn,
                code,
                msg_template,
            )

    @staticmethod
    def _transform_individual_value(
        content: dict[UUID, str | None],
        updated_content: dict[UUID, str | None],
        data_issues: list[model.CaseDataIssue],
        col_id: UUID,
        transform_fn: Callable,
        code: str,
        msg_template: str,
    ) -> None:
        """Transform one value and append its issue, if any."""
        orig_value = content[col_id]
        new_value: str | None | NoReturn = transform_fn(orig_value)  # type: ignore[assignment]
        if new_value == NoReturn:
            # No mapping found
            data_issues.append(
                model.CaseDataIssue(
                    col_id=col_id,
                    original_value=orig_value,
                    updated_value=None,
                    data_issue_type=DataIssueType.INVALID,
                    code=code,
                    message=msg_template.format(orig_value=orig_value),
                )
            )
            # None is not added to updated_content, since an explicit None value is interpreted as deletion of a value during update
            return
        if new_value != orig_value:
            # Value transformed
            data_issues.append(
                model.CaseDataIssue(
                    col_id=col_id,
                    original_value=orig_value,
                    updated_value=new_value,
                    data_issue_type=DataIssueType.TRANSFORMED,
                    code=code,
                    message="Value transformed",
                )
            )
        # Add to updated_content
        updated_content[col_id] = new_value

    def transform_value_pairs(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
    ) -> None:
        """Validate and derive related values across dimension columns.

        This method assumes that only standard values are present in updated_contents.
        It mutates validated content and issue lists in place, and sorts the complete
        case type's ordered time-column lists by descending resolution.

        Args:
            contents: Original case content dictionaries in batch order.
            updated_contents: Validated content dictionaries to mutate.
            data_issues_list: Issue lists to append to in the same order.

        Raises:
            NotImplementedError: If a numeric unit pair has no conversion multiplier.
        """
        # @ABAC: use CompleteCaseType to go over allowed Dims and Cols
        for dim in self.complete_case_type.dims.values():
            assert dim.id is not None
            dim_type = self.complete_case_type.ref_dims[dim.ref_dim_id]
            col_ids = self.complete_case_type.ordered_col_ids_by_dim[dim.id]
            self._transform_value_pairs_for_dim(
                dim_type.dim_type,
                col_ids,
                contents,
                updated_contents,
                data_issues_list,
            )

    def _transform_value_pairs_for_dim(
        self,
        dim_type: enum.DimType,
        col_ids: list[UUID],
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
    ) -> None:
        """Dispatch paired-value transformations for one dimension."""
        # Handle each type of dimension
        if dim_type == enum.DimType.GEO:
            col_pairs = CaseValidator._get_col_pairs(col_ids)
            self._transform_geo_value_pairs(
                contents, updated_contents, data_issues_list, col_pairs
            )
        elif dim_type == enum.DimType.TIME:
            # Sort col_pairs by time resolution descending (DAY, WEEK, MONTH, QUARTER, YEAR)
            col_ids.sort(
                key=lambda x: enum.ColTypeOrder.TIME_RESOLUTION_DESC.value.get(
                    self.complete_case_type.ref_cols[
                        self.complete_case_type.cols[x].ref_col_id
                    ].col_type,
                    len(col_ids),
                )
            )
            col_pairs = CaseValidator._get_col_pairs(col_ids)
            self._transform_time_value_pairs(
                contents, updated_contents, data_issues_list, col_pairs
            )
        elif dim_type == enum.DimType.NUMBER:
            col_pairs = CaseValidator._get_col_pairs(col_ids)
            self._transform_number_value_pairs(
                contents, updated_contents, data_issues_list, col_pairs
            )

    def calculate_case_date(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: CaseBatchUploadResult,
        updated_contents: list[dict[UUID, str | None] | None],
    ) -> None:
        """Update uploaded cases' dates from the highest-resolution time value.

        The command's case objects and corresponding result issue information are
        mutated in place. Cases without configured or populated date columns are left
        unchanged.

        Args:
            cmd: Upload command whose case dates may be updated.
            batch_result: Result receiving informational date-change entries.
            updated_contents: Validated values used to derive dates.

        Raises:
            AssertionError: If aligned result state is missing or a selected date value
                is not in ISO date form.
        """
        # Determine Cols from which the case date needs to be derived
        # Calculate case date where possible
        # @ABAC: use CompleteCaseType to determine Dim, if any, for case date
        case_date_dim_id = self.complete_case_type.case_date_dim_id
        if case_date_dim_id is None:
            case_date_col_mappers = {}
        else:
            # @ABAC: use CompleteCaseType to determine Cols for case date Dim
            cols = [
                self.complete_case_type.cols[x]
                for x in self.complete_case_type.ordered_col_ids_by_dim[
                    case_date_dim_id
                ]
            ]
            case_date_col_mappers = case_service_get_case_date_col_mappers_from_cols(
                cols,
                self.complete_case_type.ref_cols,
            )
        if not case_date_col_mappers:
            # No case date columns defined, skip calculation
            return

        # Calculate case dates
        for case_for_upload, case_result, updated_content in zip(
            cmd.case_batch.cases, batch_result.cases, updated_contents
        ):
            case = case_for_upload.case
            if case is None:
                continue
            assert updated_content is not None
            assert case_result is not None
            for col_id, mapper in case_date_col_mappers.items():
                iso_datetime_value: str | None = updated_content.get(col_id)
                if iso_datetime_value is None:
                    continue
                if ISODATE_PATTERN.fullmatch(iso_datetime_value) is None:
                    raise AssertionError(
                        f"Unexpected non-ISO datetime value {iso_datetime_value} for case date calculation"
                    )
                orig_case_date = case.timed_at
                case.timed_at = mapper(iso_datetime_value)
                if case.timed_at != orig_case_date:
                    case_result.add_info(
                        code="b2c3d4e5",
                        message="Case date updated based on TIME dimension column",
                    )
                break  # cols are sorted by descending resolution; stop at the first (highest-resolution) non-None value

    def _transform_geo_value_pairs(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pairs: list[tuple[UUID, UUID]],
    ) -> None:
        """Validate and transform GEO pairs of values.

        Applies only to GEO_REGION-GEO_REGION column pairs.
        """
        for col_pair in col_pairs:
            col1 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[0]].ref_col_id
            ]
            col2 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[1]].ref_col_id
            ]
            if (
                col1.col_type != ColType.GEO_REGION
                or col2.col_type != ColType.GEO_REGION
            ):
                continue
            assert col1.region_set_id is not None
            assert col2.region_set_id is not None
            region_relation_map = self.region_relation_maps.get(
                (col1.region_set_id, col2.region_set_id), {}
            )
            for content, updated_content, data_issues in zip(
                contents, updated_contents, data_issues_list
            ):
                if content is None:
                    continue
                assert updated_content is not None
                assert data_issues is not None
                from_region_id = updated_content.get(col_pair[0])
                if from_region_id is None:
                    continue
                to_region_id = region_relation_map.get(from_region_id)
                if to_region_id is None:
                    continue

                self._set_derived_value(
                    content,
                    updated_content,
                    data_issues,
                    "f8d3e9a2",
                    col_pair,
                    to_region_id,
                )

    def _transform_time_value_pairs(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pairs: list[tuple[UUID, UUID]],
    ) -> None:
        """Validate and transform TIME pairs of values."""
        for col_pair in col_pairs:
            ref_col1 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[0]].ref_col_id
            ]
            ref_col2 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[1]].ref_col_id
            ]
            self._transform_time_value_pair(
                contents,
                updated_contents,
                data_issues_list,
                col_pair,
                ref_col1,
                ref_col2,
            )

    def _transform_time_value_pair(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pair: tuple[UUID, UUID],
        ref_col1: model.RefCol,
        ref_col2: model.RefCol,
    ) -> None:
        """Build and apply the time transformer for one directed column pair."""
        if (
            ref_col1.col_type not in ColTypeSet.TIME.value
            or ref_col2.col_type not in ColTypeSet.TIME.value
        ):
            # Skip if columns are not TIME types
            return
        from_time_unit = self.COL_TYPE_TO_TIME_UNIT[ref_col1.col_type]
        to_time_unit = self.COL_TYPE_TO_TIME_UNIT[ref_col2.col_type]
        # For TIME dimension: use IsoTimeTransformer with TimeUnitTransformStrategy.EXACT_ONLY to transform from-values to to-values. When no transformation is possible (e.g. from MONTH to DAY), skip that pair of cols to avoid a call to the IsoTimeTransformer.
        # Skip if transformation is not possible
        if not IsoTimeTransformer.can_transform_time(from_time_unit, to_time_unit):
            return
        # Create IsoTimeTransformer for this transformation
        time_transformer = IsoTimeTransformer(
            field_name="time_value",
            src_unit=from_time_unit,
            tgt_unit=to_time_unit,
            strategy=TimeUnitTransformStrategy.EXACT_ONLY,
        )
        for content, updated_content, data_issues in zip(
            contents, updated_contents, data_issues_list
        ):
            self._transform_time_value(
                content,
                updated_content,
                data_issues,
                col_pair,
                ref_col1,
                time_transformer,
            )

    def _transform_time_value(
        self,
        content: dict[UUID, str | None] | None,
        updated_content: dict[UUID, str | None] | None,
        data_issues: list[model.CaseDataIssue] | None,
        col_pair: tuple[UUID, UUID],
        ref_col: model.RefCol,
        time_transformer: IsoTimeTransformer,
    ) -> None:
        """Validate and transform one content value for a time pair."""
        if content is None:
            return
        assert updated_content is not None
        assert data_issues is not None
        from_time = updated_content.get(col_pair[0])
        if from_time is None:
            return
        # Check if from_time is a valid time value for col1's type
        if self.TIME_MATCHERS[ref_col.col_type](from_time) is NoReturn:
            return
        # Transform the time value using ObjectAdapter
        try:
            adapter = ObjectAdapter({"time_value": from_time})
            transformed_adapter = time_transformer.transform(adapter)
        except (RuntimeError, ValueError):
            # Skip if transformation fails
            return
        to_time = transformed_adapter.get("time_value")
        if to_time is None:
            return
        self._set_derived_value(
            content,
            updated_content,
            data_issues,
            "d4e2f3a4",
            col_pair,
            to_time,
        )

    def _transform_number_value_pairs(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pairs: list[tuple[UUID, UUID]],
    ) -> None:
        """Derive related numeric and interval values in place.

        Applies only to DECIMAL_XXX-INTERVAL and INTERVAL-INTERVAL column pairs.

        Args:
            contents: Original case content dictionaries in batch order.
            updated_contents: Validated content dictionaries to mutate.
            data_issues_list: Issue lists to append to in the same order.
            col_pairs: Directed column pairs to inspect.

        Raises:
            NotImplementedError: If a source and target unit pair has no multiplier.
        """
        for col_pair in col_pairs:
            ref_col1 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[0]].ref_col_id
            ]
            ref_col2 = self.complete_case_type.ref_cols[
                self.complete_case_type.cols[col_pair[1]].ref_col_id
            ]
            multiplier = (
                1.0
                if ref_col1.unit == ref_col2.unit
                else self.UNIT_PAIR_MULTIPLIER_MAP.get(
                    (ref_col1.unit, ref_col2.unit)  # type: ignore[arg-type]
                )
            )
            if multiplier is None:
                raise NotImplementedError(
                    f"No multiplier found for unit pair ({ref_col1.unit}, {ref_col2.unit})"
                )

            # Only handle DECIMAL_XXX-INTERVAL and INTERVAL-INTERVAL pairs
            is_col1_decimal = ref_col1.col_type in ColTypeSet.NUMBER.value
            is_col2_interval = ref_col2.col_type == ColType.INTERVAL
            is_col1_interval = ref_col1.col_type == ColType.INTERVAL

            # DECIMAL_XXX -> INTERVAL transformation
            if is_col1_decimal and is_col2_interval:
                self._transform_decimal_to_interval(
                    contents,
                    updated_contents,
                    data_issues_list,
                    col_pair,
                    ref_col2,
                    multiplier,
                )

            # INTERVAL -> INTERVAL transformation using IntervalToIntervalTransformer
            elif is_col1_interval and is_col2_interval:
                self._transform_interval_to_interval(
                    contents,
                    updated_contents,
                    data_issues_list,
                    col_pair,
                    ref_col1,
                    ref_col2,
                    multiplier,
                )

    def _transform_decimal_to_interval(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pair: tuple[UUID, UUID],
        col2: model.RefCol,
        multiplier: float,
    ) -> None:
        """Process DECIMAL_XXX -> INTERVAL transformation."""
        # Check if we have an interval transformer for col2's concept set
        if col2.concept_set_id is None:
            return
        interval_transformer = self.interval_transformers.get(col2.concept_set_id)
        if interval_transformer is None:
            return

        for content, updated_content, data_issues in zip(
            contents, updated_contents, data_issues_list
        ):
            self._transform_decimal_content_to_interval(
                content,
                updated_content,
                data_issues,
                col_pair,
                interval_transformer,
                multiplier,
            )

    def _transform_decimal_content_to_interval(
        self,
        content: dict[UUID, str | None] | None,
        updated_content: dict[UUID, str | None] | None,
        data_issues: list[model.CaseDataIssue] | None,
        col_pair: tuple[UUID, UUID],
        interval_transformer: IntervalTransformer,
        multiplier: float,
    ) -> None:
        """Transform one decimal value into its corresponding interval ID."""
        if content is None:
            return
        assert updated_content is not None
        assert data_issues is not None
        from_number_str = updated_content.get(col_pair[0])
        if from_number_str is None:
            return
        from_number = float(from_number_str)
        if not interval_transformer.is_transformable(from_number):
            return
        # Use the interval transformer with "value" field name
        adapter = ObjectAdapter({"value": from_number * multiplier})
        transformed_adapter = interval_transformer.transform(adapter)
        to_interval_id = transformed_adapter.get("value")
        if to_interval_id is None:
            return
        if updated_content.get(col_pair[1]) is not None:
            return
        self._set_derived_value(
            content,
            updated_content,
            data_issues,
            "c9d4e1f2",
            col_pair,
            to_interval_id,
        )

    def _transform_interval_to_interval(
        self,
        contents: list[dict[UUID, str | None] | None],
        updated_contents: list[dict[UUID, str | None] | None],
        data_issues_list: list[list[model.CaseDataIssue] | None],
        col_pair: tuple[UUID, UUID],
        ref_col1: model.RefCol,
        ref_col2: model.RefCol,
        multiplier: float,
    ) -> None:
        """Process INTERVAL -> INTERVAL transformation using IntervalToIntervalTransformer."""
        interval_to_interval_transformer = (
            self._create_interval_to_interval_transformer(
                ref_col1, ref_col2, multiplier
            )
        )
        if interval_to_interval_transformer is None:
            return

        for content, updated_content, data_issues in zip(
            contents, updated_contents, data_issues_list
        ):
            if content is None:
                continue
            assert updated_content is not None
            assert data_issues is not None
            from_interval_id = updated_content.get(col_pair[0])
            if from_interval_id is None:
                continue
            to_interval_id = self._transform_interval_id(
                interval_to_interval_transformer, from_interval_id
            )
            if to_interval_id is None:
                continue
            if updated_content.get(col_pair[1]) is not None:
                continue

            self._set_derived_value(
                content,
                updated_content,
                data_issues,
                "a8f2d5e7",
                col_pair,
                to_interval_id,
            )

    def _create_interval_to_interval_transformer(
        self,
        ref_col1: model.RefCol,
        ref_col2: model.RefCol,
        multiplier: float,
    ) -> IntervalToIntervalTransformer | None:
        """Create a compatible transformer for two interval concept sets."""
        # Check if both columns have concept sets
        if ref_col1.concept_set_id is None or ref_col2.concept_set_id is None:
            return None
        # Skip if trying to map to the same concept set
        if ref_col1.concept_set_id == ref_col2.concept_set_id:
            return None
        # Get interval transformers for both concept sets
        src_transformer = self.interval_transformers.get(ref_col1.concept_set_id)
        tgt_transformer = self.interval_transformers.get(ref_col2.concept_set_id)
        if src_transformer is None or tgt_transformer is None:
            return None
        try:
            # Create IntervalToIntervalTransformer
            return IntervalToIntervalTransformer(
                src_field="interval_value",
                src_interval_names=src_transformer._interval_names,
                src_lower_bounds=[
                    float(x) * multiplier for x in src_transformer._lower_bounds
                ],
                src_upper_bounds=[
                    float(x) * multiplier for x in src_transformer._upper_bounds
                ],
                tgt_interval_names=tgt_transformer._interval_names,
                tgt_lower_bounds=[float(x) for x in tgt_transformer._lower_bounds],
                tgt_upper_bounds=[float(x) for x in tgt_transformer._upper_bounds],
                src_lower_bound_is_inclusive=src_transformer._lower_bound_is_inclusive,
                src_upper_bound_is_inclusive=src_transformer._upper_bound_is_inclusive,
                tgt_lower_bound_is_inclusive=tgt_transformer._lower_bound_is_inclusive,
                tgt_upper_bound_is_inclusive=tgt_transformer._upper_bound_is_inclusive,
                on_no_match=OnException.SET_NONE,
                transform_strategy=IntervalTransformStrategy.CONTAINS_ONLY,
            )
        except (TypeError, ValueError, OverflowError):
            # Skip if transformer creation fails
            return None

    @staticmethod
    def _transform_interval_id(
        transformer: IntervalToIntervalTransformer, from_interval_id: str
    ) -> str | None:
        """Transform an interval ID, returning ``None`` when it cannot be mapped."""
        # Check if transformation is possible
        if not transformer.is_transformable(from_interval_id):
            return None
        # Transform the interval value using ObjectAdapter
        try:
            adapter = ObjectAdapter({"interval_value": from_interval_id})
            transformed_adapter = transformer.transform(adapter)
        except (RuntimeError, ValueError):
            # Skip if transformation fails
            return None
        return transformed_adapter.get("interval_value")

    def _set_derived_value(
        self,
        content: dict[UUID, str | None],
        updated_content: dict[UUID, str | None],
        data_issues: list[model.CaseDataIssue],
        code: str,
        col_pair: tuple,
        new_value: str,
    ) -> None:
        """Set a derived value and append its issue record in place.

        Args:
            content: Original content used to describe the derivation.
            updated_content: Validated content dictionary to mutate.
            data_issues: Issue list to append to.
            code: Data issue code for the derivation.
            col_pair: Source and target column identifiers.
            new_value: Derived target value.
        """
        # Add derived value to updated_content
        orig_updated_value = updated_content.get(col_pair[1])
        if new_value == orig_updated_value and col_pair[1] in updated_content:
            # Same value, no need to log data issue
            return
        updated_content[col_pair[1]] = new_value

        # Log data issue in validation report
        if col_pair[1] in updated_content and orig_updated_value is not None:
            # Overwrite existing different value
            data_issues.append(
                model.CaseDataIssue(
                    col_id=col_pair[1],
                    original_value=content.get(col_pair[1]),
                    updated_value=new_value,
                    data_issue_type=DataIssueType.CONFLICT,
                    code=code,
                    message=f"Value derived from '{content.get(col_pair[0])}' in more than one way ('{orig_updated_value}', '{new_value}')",
                )
            )
        else:
            # Set derived value
            data_issues.append(
                model.CaseDataIssue(
                    col_id=col_pair[1],
                    original_value=content.get(col_pair[1]),
                    updated_value=new_value,
                    data_issue_type=DataIssueType.DERIVED,
                    code=code,
                    message=f"Value derived from '{content.get(col_pair[0])}'",
                )
            )

    def _init_metadata(self) -> None:
        """Initialize all lookup metadata used by validation."""
        self._init_set_metadata()
        self._init_regex_metadata()
        self._init_concept_metadata()
        self._init_region_metadata()
        self._init_organization_metadata()

    def _init_set_metadata(self) -> None:
        """Collect unique concept, interval, and region set identifiers."""
        self.concept_set_ids = set()
        self.interval_concept_set_ids = set()
        self.region_set_ids = set()
        # Get unique concept and region sets across the complete CaseType
        # @ABAC: use CompleteCaseType to determine RefCols
        for ref_col in self.complete_case_type.ref_cols.values():
            if ref_col.col_type in ColTypeSet.HAS_CONCEPT_SET.value:
                assert ref_col.concept_set_id
                self.concept_set_ids.add(ref_col.concept_set_id)
                if ref_col.col_type == ColType.INTERVAL:
                    self.interval_concept_set_ids.add(ref_col.concept_set_id)
            elif ref_col.col_type in ColTypeSet.HAS_REGION_SET.value:
                assert ref_col.region_set_id
                self.region_set_ids.add(ref_col.region_set_id)

    def _init_regex_metadata(self) -> None:
        """Compile regular-language patterns by reference-column identifier."""
        self.regex_patterns = {}
        # @ABAC: use CompleteCaseType to determine RefCols
        for ref_col in self.complete_case_type.ref_cols.values():
            if ref_col.col_type != ColType.REGULAR_LANGUAGE:
                continue
            assert ref_col.id is not None
            assert ref_col.regex is not None
            self.regex_patterns[ref_col.id] = re.compile(ref_col.regex)

    def _init_concept_metadata(self) -> None:
        """Initialize concept lookups, relations, and interval transformers.

        Raises:
            ValueError: If an interval concept lacks a lower or upper boundary or an
                inclusivity flag.
        """
        self.concept_value_maps = {}
        self.concept_relation_maps = {}
        self.interval_transformers = {}

        # Retrieve relevant concept sets, concepts, and relations
        concept_set_concepts_map, concepts, concept_contained_in = (
            self._retrieve_concept_data()
        )

        # Fill concept_value_maps
        for concept_set_id, concept_ids in concept_set_concepts_map.items():
            self.concept_value_maps[concept_set_id] = (
                {str(x).lower(): str(x) for x in concept_ids}
                | {concepts[x].code.lower(): str(x) for x in concept_ids}
                | {
                    concepts[x].name.lower(): str(x)  # type: ignore[union-attr]
                    for x in concept_ids
                    if concepts[x].name is not None
                }
            )

        # Fill in concept relation maps
        for (
            from_concept_set_id,
            to_concept_set_id,
        ), mapping in concept_contained_in.items():
            self.concept_relation_maps.setdefault(
                (from_concept_set_id, to_concept_set_id), {}
            )
            self.concept_relation_maps[(from_concept_set_id, to_concept_set_id)].update(
                mapping
            )

        # Fill in interval mappers
        for concept_set_id in self.interval_concept_set_ids:
            interval_concepts = [
                concepts[x] for x in concept_set_concepts_map[concept_set_id]
            ]
            props = [x.props or {} for x in interval_concepts]
            lower_bounds = [x.get("lb") for x in props]
            upper_bounds = [x.get("ub") for x in props]
            lower_bound_is_inclusive = [x.get("lb_in") for x in props]
            upper_bound_is_inclusive = [x.get("ub_in") for x in props]
            if any(x is None for x in lower_bounds + upper_bounds):
                raise ValueError(
                    f"Interval concept set {concept_set_id} has concepts with missing lb or ub properties"
                )
            if any(
                x is None for x in lower_bound_is_inclusive + upper_bound_is_inclusive
            ):
                raise ValueError(
                    f"Interval concept set {concept_set_id} has concepts with missing lb_in or ub_in properties"
                )
            self.interval_transformers[concept_set_id] = IntervalTransformer(
                "value",  # src_field should match the field name used in ObjectAdapter
                [str(x.id) for x in interval_concepts],
                lower_bounds,
                upper_bounds,
                lower_bound_is_inclusive=cast(list[bool], lower_bound_is_inclusive),
                upper_bound_is_inclusive=cast(list[bool], upper_bound_is_inclusive),
                on_no_match=OnException.SET_NONE,
            )

    def _init_region_metadata(self) -> None:
        """Initialize region lookups and directed containment relations."""
        self.region_value_maps = {}
        self.region_relation_maps = {}
        self.region_contained_in = {}
        self.regions = {}

        # Retrieve relevant regions and relations
        regions, region_set_regions_map, region_contained_in = (
            self._retrieve_region_data()
        )

        # Store regions for lookup
        self.regions = regions

        # Fill in region value maps
        for region_set_id in self.region_set_ids:
            curr_regions = [regions[x] for x in region_set_regions_map[region_set_id]]
            self.region_value_maps[region_set_id] = (  # type: ignore[arg-type]
                {str(x.id).lower(): str(x.id) for x in curr_regions}  # type: ignore[assignment]
                | {x.code.lower(): str(x.id) for x in curr_regions if x.code}
                | {x.name.lower(): str(x.id) for x in curr_regions if x.name}
            )

        # Fill in region relation maps
        for (
            from_region_set_id,
            to_region_set_id,
        ), mapping in region_contained_in.items():
            self.region_relation_maps.setdefault(
                (from_region_set_id, to_region_set_id), {}
            )
            self.region_relation_maps[(from_region_set_id, to_region_set_id)].update(
                mapping
            )

    def _init_organization_metadata(self) -> None:
        """Initialize organization lookups by ID, code, and name."""
        self.organization_value_map = {}

        # Retrieve organizations
        organizations = self._retrieve_organization_data()

        # Fill in organization value map
        self.organization_value_map = (
            {str(x.id).lower(): str(x.id) for x in organizations}
            | {x.code.lower(): str(x.id) for x in organizations if x.code}
            | {x.name.lower(): str(x.id) for x in organizations if x.name}
        )

    def _retrieve_concept_data(
        self,
    ) -> tuple[
        dict[UUID, set[UUID]],
        dict[UUID, model.Concept],
        dict[tuple[UUID, UUID], dict[str, str]],
    ]:
        """Retrieve concepts and build set membership and containment mappings.

        Returns:
            Concept IDs by set, concepts by ID, and directed containment mappings
            keyed by source and target concept sets.
        """
        app = self.case_service.app
        # Retrieve relevant concepts
        concepts: dict[UUID, model.Concept] = {
            x.id: x
            for x in app.handle(
                command.ConceptCrudCommand(
                    operation=CrudOperation.READ_ALL,
                    query_filter=UuidSetFilter(
                        key="concept_set_id", members=frozenset(self.concept_set_ids)
                    ),
                )
            )
        }
        # Map concepts to sets
        concept_set_concepts_map: dict[UUID, set[UUID]] = map_paired_elements(  # type: ignore[assignment]
            [(x.concept_set_id, x.id) for x in concepts.values()],
            as_set=True,
        )

        # concept_contained_in maps (from_concept_set_id, to_concept_set_id) to map from_concept_id to to_concept_id
        concept_contained_in: dict[tuple[UUID, UUID], dict[str, str]] = {}
        concept_relations: list[model.ConceptRelation] = app.handle(
            command.ConceptRelationCrudCommand(
                operation=CrudOperation.READ_ALL,
                query_filter=CompositeFilter(
                    filters=[
                        UuidSetFilter(
                            key="from_concept_id",
                            members=frozenset(concepts.keys()),
                        ),
                        UuidSetFilter(
                            key="to_concept_id",
                            members=frozenset(concepts.keys()),
                        ),
                    ],
                    operator=LogicalOperator.AND,
                ),
            )
        )
        for concept_relation in concept_relations:
            from_concept = concepts[concept_relation.from_concept_id]
            to_concept = concepts[concept_relation.to_concept_id]
            if concept_relation.relation == ConceptRelationType.CONTAINS:
                # Swap concepts to convert from contains to is-contained-in
                from_concept, to_concept = to_concept, from_concept
            else:
                # Only contains and is-contained-in relationships considered
                continue
            key = (from_concept.concept_set_id, to_concept.concept_set_id)
            concept_contained_in.setdefault(key, {})
            assert from_concept.id is not None
            assert to_concept.id is not None
            concept_contained_in[key][str(from_concept.id)] = str(to_concept.id)

        return concept_set_concepts_map, concepts, concept_contained_in

    def _retrieve_region_data(
        self,
    ) -> tuple[
        dict[UUID, model.Region],
        dict[UUID, set[UUID]],
        dict[tuple[UUID, UUID], dict[str, str]],
    ]:
        """Retrieve regions and build set membership and containment mappings.

        Returns:
            Regions by ID, region IDs by set, and directed containment mappings keyed
            by source and target region sets.
        """
        app = self.case_service.app
        # Retrieve relevant regions
        regions: dict[UUID, model.Region] = {
            x.id: x
            for x in app.handle(
                command.RegionCrudCommand(
                    operation=CrudOperation.READ_ALL,
                    query_filter=UuidSetFilter(
                        key="region_set_id", members=frozenset(self.region_set_ids)
                    ),
                )
            )
        }
        # Map regions to sets
        region_set_regions_map: dict[UUID, set[UUID]] = map_paired_elements(  # type: ignore[assignment]
            [(x.region_set_id, x.id) for x in regions.values()],
            as_set=True,
        )

        # Retrieve region relations
        region_contained_in: dict[tuple[UUID, UUID], dict[str, str]] = {}
        region_relations: list[model.RegionRelation] = app.handle(
            command.RegionRelationCrudCommand(
                operation=CrudOperation.READ_ALL,
            )
        )
        region_relations = [
            x
            for x in region_relations
            if x.from_region_id in regions and x.to_region_id in regions
        ]
        for region_relation in region_relations:
            from_region = regions[region_relation.from_region_id]
            to_region = regions[region_relation.to_region_id]
            if region_relation.relation == RegionRelationType.CONTAINS:
                # Swap regions to convert from contains to is-contained-in
                from_region, to_region = to_region, from_region
            else:
                # Only contains and is-contained-in relationships considered
                continue
            key = (from_region.region_set_id, to_region.region_set_id)
            region_contained_in.setdefault(key, {})
            assert from_region.id is not None
            assert to_region.id is not None
            region_contained_in[key][str(from_region.id)] = str(to_region.id)

        return regions, region_set_regions_map, region_contained_in

    def _retrieve_organization_data(
        self,
    ) -> list[model.Organization]:
        """Retrieve all organizations available through the application.

        Returns:
            Organizations returned by the application command lifecycle.
        """
        app = self.case_service.app
        # Retrieve relevant organizations
        organizations: list[model.Organization] = app.handle(
            command.OrganizationCrudCommand(
                operation=CrudOperation.READ_ALL,
            )
        )
        return organizations

    @staticmethod
    def _get_col_pairs(col_ids: list[UUID]) -> list[tuple[UUID, UUID]]:
        """Generate all pairs of column IDs in both directions."""
        return list(combinations(col_ids, 2)) + list(combinations(col_ids[::-1], 2))
