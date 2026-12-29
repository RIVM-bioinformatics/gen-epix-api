"""Handle CRUD operations for case-set-member entities.

Complex association entity with extensive ABAC logic.
"""

from collections.abc import Iterable
from typing import cast
from uuid import UUID

from gen_epix.casedb.domain import command, enum, exc, model
from gen_epix.casedb.domain.policy.pdp import BasePolicyDecisionPoint
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.casedb.services.case.crud_common import (
    _crud_cascade_delete,
    get_case_abac_from_command,
)
from gen_epix.fastapp import CrudOperation
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import (
    CompositeFilter,
    EqualsUuidFilter,
    Filter,
    LogicalOperator,
    UuidSetFilter,
)

_ALLOWED_CASE_SET_MEMBER_FILTER_KEYS_WITH_ABAC = {"case_id", "case_set_id", "id"}
_UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS = "Unable to verify access to case set members"


def case_service_crud_case_set_member(
    self: BaseCaseService, cmd: command.CaseSetMemberCrudCommand
) -> (
    list[model.CaseSetMember]
    | model.CaseSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """Handle CRUD operations for CaseSetMember entities."""
    with self.repository.uow() as uow:
        pdp: BasePolicyDecisionPoint = self.app.pdp  # type: ignore[assignment]
        if pdp.is_exempted(cmd):
            _crud_cascade_delete(self, uow, cmd)
            return _crud_case_set_member_without_abac(self, uow, cmd)
        return _crud_case_set_member_with_abac(self, uow, cmd)


def _crud_case_set_member_without_abac(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    cmd: command.CaseSetMemberCrudCommand,
) -> (
    list[model.CaseSetMember]
    | model.CaseSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """CaseSetMember admin command handling."""
    # Non-ABAC restrictions not enforced anywhere else
    if cmd.is_create() or cmd.is_update():
        # Verify that the case set and case have the same CaseType
        self._verify_case_set_member_case_type(
            cmd.user, cast(list[model.CaseSetMember], cmd.get_objs())
        )

    _crud_cascade_delete(self, uow, cmd)
    return self.crud(cmd)  # type: ignore[return-value]


def _get_readable_case_ids(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    user_id: UUID,
    case_abac: model.CaseAbac,
    case_ids: set[UUID],
) -> set[UUID]:
    """Return requested case IDs readable under the effective ABAC policy."""
    if not case_ids:
        return set()

    result_set: Iterable[tuple[UUID, UUID]] = self.repository.read_fields(
        uow,
        user_id,
        model.Case,
        ["id", "case_type_id"],
        filter=UuidSetFilter(key="id", members=frozenset(case_ids)),
    )
    case_ids_by_type: dict[UUID, list[UUID]] = {}
    for case_id, case_type_id in result_set:
        case_ids_by_type.setdefault(case_type_id, []).append(case_id)

    readable_case_ids: set[UUID] = set()
    for case_type_id, typed_case_ids in case_ids_by_type.items():
        try:
            readable_cases, _ = self._retrieve_cases_with_content_right(
                uow,
                user_id,
                case_abac,
                enum.CaseRight.READ_CASE,
                case_type_id,
                case_ids=typed_case_ids,
                filter_content=False,
                apply_max_n_cases=False,
                raise_on_no_access=False,
            )
        except exc.UnauthorizedAuthError:
            continue
        readable_case_ids.update(
            case.id for case in readable_cases if case.id is not None
        )

    return readable_case_ids


def _get_case_set_ids_with_content_right(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    user_id: UUID,
    pdp: BasePolicyDecisionPoint,
    case_abac: model.CaseAbac,
    right: enum.CaseRight,
    case_set_ids: set[UUID],
) -> set[UUID]:
    """Return requested case-set IDs accessible with ``right``."""
    if not case_set_ids:
        return set()

    case_sets = self._retrieve_case_sets_with_content_right(
        uow,
        user_id,
        pdp,
        case_abac,
        right,
        filter=UuidSetFilter(key="id", members=frozenset(case_set_ids)),
    )
    return {case_set.id for case_set in case_sets if case_set.id is not None}


def _crud_case_set_member_with_abac(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    cmd: command.CaseSetMemberCrudCommand,
) -> (
    list[model.CaseSetMember]
    | model.CaseSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """Handle case-set membership under current user restrictions.

    Create operations:
    - Requires matching CaseType between Case and CaseSet
    - Requires (readable Case, writable CaseSet)

    Read operations:
    - READ_ALL: requires an explicit Case, CaseSet and/or CaseSetMember ID query
      filter
    - READ_SOME and READ_ONE: requires (readable Case, readable CaseSet)
    - EXISTS_SOME and EXISTS_ONE: same as READ_SOME and READ_ONE

    Update operations: not allowed, CaseSetMembers are immutable

    Delete operations:
    - DELETE_ALL: requires an explicit Case, CaseSet and/or CaseSetMember ID query
      filter
    - DELETE_SOME and DELETE_ONE: requires (readable Case, writable CaseSet)

    Args:
        self: Case service handling the command.
        uow: Active unit of work reserved for CRUD coordination.
        cmd: CaseSetMember CRUD command.

    Returns:
        Result returned by delegated CRUD handling.

    Raises:
        UnauthorizedAuthError: If a restricted user requests an unsupported
            operation or the returned rows cannot be verified.
        InvalidArgumentsError: If a filtered bulk read requests pagination while
            case access filtering is active.
    """
    assert cmd.user is not None and cmd.user.id is not None

    if cmd.is_update():
        raise exc.UnauthorizedAuthError(
            "85539cf8",
            f"Operation {cmd.operation.value} not allowed for case set members for this user",
        )

    case_abac = get_case_abac_from_command(cmd)
    if case_abac is None:
        raise exc.UnauthorizedAuthError(
            "58bcfdde", "Case ABAC metadata is required for case set members"
        )

    if cmd.is_read_all() or cmd.is_delete_all():
        _check_bounded_query_filter(cmd)
        if cmd.limit or cmd.offset:
            raise exc.InvalidArgumentsError(
                "d62b3eb6",
                f"Pagination is not supported for case-set member bulk {'reads' if cmd.is_read_all() else 'deletes'} with case access filtering.",
            )

    user_id = cmd.user.id
    pdp: BasePolicyDecisionPoint = self.app.pdp  # type: ignore[assignment]

    match cmd.operation:
        case CrudOperation.CREATE_ONE | CrudOperation.CREATE_SOME:
            create_member_result = cmd.get_objs()
            if not isinstance(create_member_result, list) or any(
                not isinstance(member, model.CaseSetMember)
                for member in create_member_result
            ):
                raise exc.UnauthorizedAuthError(
                    "9ef9c356", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            create_members = cast(list[model.CaseSetMember], create_member_result)
            readable_case_ids = _get_readable_case_ids(
                self,
                uow,
                user_id,
                case_abac,
                {member.case_id for member in create_members},
            )
            writable_case_set_ids = _get_case_set_ids_with_content_right(
                self,
                uow,
                user_id,
                pdp,
                case_abac,
                enum.CaseRight.WRITE_CASE_SET,
                {member.case_set_id for member in create_members},
            )
            if any(
                member.case_id not in readable_case_ids
                or member.case_set_id not in writable_case_set_ids
                for member in create_members
            ):
                raise exc.UnauthorizedAuthError(
                    "65b21905",
                    "Creating members requires readable cases and writable case sets",
                )
            self._verify_case_set_member_case_type(cmd.user, create_members)
            return self.crud(cmd)  # type: ignore[return-value]

        case CrudOperation.READ_ONE | CrudOperation.READ_SOME | CrudOperation.READ_ALL:
            result = self.crud(cmd)
            if result is None:
                return None
            if cmd.return_id:
                if isinstance(result, UUID):
                    member_ids = [result]
                elif isinstance(result, list) and all(
                    isinstance(member_id, UUID) for member_id in result
                ):
                    member_ids = cast(list[UUID], result)
                else:
                    raise exc.UnauthorizedAuthError(
                        "81df183b", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                    )
                if not member_ids:
                    return result
                member_result = self.crud(
                    cmd.model_copy(
                        update={
                            "operation": CrudOperation.READ_SOME,
                            "obj_ids": member_ids,
                            "query_filter": None,
                            "return_id": False,
                            "limit": 0,
                            "offset": 0,
                        }
                    )
                )
            elif isinstance(result, model.CaseSetMember):
                member_result = [result]
                member_ids = []
            elif isinstance(result, list) and all(
                isinstance(member, model.CaseSetMember) for member in result
            ):
                member_result = result
                member_ids = []
            else:
                raise exc.UnauthorizedAuthError(
                    "2deaa390", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            if not isinstance(member_result, list) or any(
                not isinstance(member, model.CaseSetMember) for member in member_result
            ):
                raise exc.UnauthorizedAuthError(
                    "c214a8fd", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            case_set_members = cast(list[model.CaseSetMember], member_result)
            readable_case_ids = _get_readable_case_ids(
                self,
                uow,
                user_id,
                case_abac,
                {member.case_id for member in case_set_members},
            )
            readable_case_set_ids = _get_case_set_ids_with_content_right(
                self,
                uow,
                user_id,
                pdp,
                case_abac,
                enum.CaseRight.READ_CASE_SET,
                {member.case_set_id for member in case_set_members},
            )
            accessible_members = [
                member
                for member in case_set_members
                if member.case_id in readable_case_ids
                and member.case_set_id in readable_case_set_ids
            ]
            if cmd.return_id:
                accessible_member_ids = {
                    member.id for member in accessible_members if member.id is not None
                }
                accessible_ids = [
                    member_id
                    for member_id in member_ids
                    if member_id in accessible_member_ids
                ]
                if isinstance(result, UUID):
                    return accessible_ids[0] if accessible_ids else None
                return accessible_ids
            if isinstance(result, model.CaseSetMember):
                return accessible_members[0] if accessible_members else None
            return accessible_members

        case CrudOperation.EXISTS_ONE | CrudOperation.EXISTS_SOME:
            requested_ids = cast(list[UUID], cmd.get_obj_ids())
            if not requested_ids:
                return False if cmd.operation == CrudOperation.EXISTS_ONE else []
            existence_member_result = self.crud(
                cmd.model_copy(
                    update={
                        "operation": CrudOperation.READ_SOME,
                        "obj_ids": requested_ids,
                        "query_filter": None,
                        "return_id": False,
                        "limit": 0,
                        "offset": 0,
                    }
                )
            )
            if not isinstance(existence_member_result, list) or any(
                not isinstance(member, model.CaseSetMember)
                for member in existence_member_result
            ):
                raise exc.UnauthorizedAuthError(
                    "9ef9c356", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            existence_members = cast(list[model.CaseSetMember], existence_member_result)
            readable_case_ids = _get_readable_case_ids(
                self,
                uow,
                user_id,
                case_abac,
                {member.case_id for member in existence_members},
            )
            readable_case_set_ids = _get_case_set_ids_with_content_right(
                self,
                uow,
                user_id,
                pdp,
                case_abac,
                enum.CaseRight.READ_CASE_SET,
                {member.case_set_id for member in existence_members},
            )
            accessible_member_ids = {
                member.id
                for member in existence_members
                if member.id is not None
                and member.case_id in readable_case_ids
                and member.case_set_id in readable_case_set_ids
            }
            exists_results = [
                member_id in accessible_member_ids for member_id in requested_ids
            ]
            return (
                exists_results[0]
                if cmd.operation == CrudOperation.EXISTS_ONE
                else exists_results
            )

        case CrudOperation.DELETE_ONE | CrudOperation.DELETE_SOME:
            requested_ids = cast(list[UUID], cmd.get_obj_ids())
            if not requested_ids:
                raise exc.UnauthorizedAuthError(
                    "85539cf8", "Deleting members requires explicit member IDs"
                )
            delete_member_result = self.crud(
                cmd.model_copy(
                    update={
                        "operation": CrudOperation.READ_SOME,
                        "obj_ids": requested_ids,
                        "query_filter": None,
                        "return_id": False,
                        "limit": 0,
                        "offset": 0,
                    }
                )
            )
            if not isinstance(delete_member_result, list) or any(
                not isinstance(member, model.CaseSetMember)
                for member in delete_member_result
            ):
                raise exc.UnauthorizedAuthError(
                    "9ef9c356", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            members_to_delete = cast(list[model.CaseSetMember], delete_member_result)
            if {member.id for member in members_to_delete} != set(requested_ids):
                raise exc.UnauthorizedAuthError(
                    "85539cf8", "Unable to verify access to requested case set members"
                )

        case CrudOperation.DELETE_ALL:
            delete_member_result = self.crud(
                cmd.model_copy(
                    update={
                        "operation": CrudOperation.READ_ALL,
                        "return_id": False,
                        "limit": 0,
                        "offset": 0,
                    }
                )
            )
            if not isinstance(delete_member_result, list) or any(
                not isinstance(member, model.CaseSetMember)
                for member in delete_member_result
            ):
                raise exc.UnauthorizedAuthError(
                    "9ef9c356", _UNABLE_TO_VERIFY_CASE_SET_MEMBER_ACCESS
                )
            members_to_delete = cast(list[model.CaseSetMember], delete_member_result)

        case _:
            raise exc.UnauthorizedAuthError(
                "85539cf8",
                f"Operation {cmd.operation.value} not allowed for case set members for this user",
            )

    readable_case_ids = _get_readable_case_ids(
        self,
        uow,
        user_id,
        case_abac,
        {member.case_id for member in members_to_delete},
    )
    writable_case_set_ids = _get_case_set_ids_with_content_right(
        self,
        uow,
        user_id,
        pdp,
        case_abac,
        enum.CaseRight.WRITE_CASE_SET,
        {member.case_set_id for member in members_to_delete},
    )
    if any(
        member.case_id not in readable_case_ids
        or member.case_set_id not in writable_case_set_ids
        for member in members_to_delete
    ):
        raise exc.UnauthorizedAuthError(
            "65b21905",
            "Deleting members requires readable cases and writable case sets",
        )
    return self.crud(cmd)  # type: ignore[return-value]


def _check_bounded_field_filter(query_filter: Filter) -> bool:
    uuid_filters = (UuidSetFilter, EqualsUuidFilter)
    if not isinstance(query_filter, uuid_filters):
        return False
    return not (
        query_filter.invert
        or query_filter.key not in _ALLOWED_CASE_SET_MEMBER_FILTER_KEYS_WITH_ABAC
    )


def _check_bounded_query_filter(cmd: command.CaseSetMemberCrudCommand) -> None:
    """Require bounded case, case-set, or membership ID filters for bulk CRUD."""
    query_filter = cmd.query_filter

    if cmd.operation not in (CrudOperation.READ_ALL, CrudOperation.DELETE_ALL):
        return
    if query_filter is None:
        raise exc.InvalidArgumentsError(
            "45779e79", f"{cmd.operation.value} requires a query_filter"
        )
    if not isinstance(
        query_filter, CompositeFilter
    ) and not _check_bounded_field_filter(query_filter):
        raise exc.InvalidArgumentsError(
            "c75bfc09",
            f"{cmd.operation.value} query_filter on {query_filter.key} does not satisfy restrictions",
        )
    if not isinstance(query_filter, CompositeFilter):
        return
    if query_filter.invert or query_filter.operator not in (
        LogicalOperator.AND,
        LogicalOperator.OR,
    ):
        raise exc.InvalidArgumentsError(
            "8161be6b",
            f"{cmd.operation.value} composite query_filter must be an AND or OR",
        )

    subfilters = query_filter.filters
    if len(subfilters) > len(_ALLOWED_CASE_SET_MEMBER_FILTER_KEYS_WITH_ABAC) or any(
        not _check_bounded_field_filter(x) for x in subfilters
    ):
        raise exc.InvalidArgumentsError(
            "4ca9fa4b",
            f"{cmd.operation.value} composite query_filter contains unbounded or unsupported subfilters",
        )
