"""Handle CRUD operations for case-type-set-member entities."""

from uuid import UUID

import gen_epix.casedb.domain.command as command
import gen_epix.casedb.domain.model as model
from gen_epix.casedb.domain.policy.pdp import BasePolicyDecisionPoint
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.casedb.services.case.crud_common import (
    _crud_cascade_delete,
    crud_with_access_filter,
    get_ref_data_access_from_command,
)
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork


def case_service_crud_case_type_set_member(
    self: BaseCaseService, cmd: command.CaseTypeSetMemberCrudCommand
) -> (
    list[model.CaseTypeSetMember]
    | model.CaseTypeSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """Handle CRUD operations for CaseTypeSetMember entities."""
    with self.repository.uow() as uow:
        assert cmd.user is not None
        pdp: BasePolicyDecisionPoint = self.app.pdp  # type: ignore[assignment]
        if pdp.is_exempted(cmd):
            _crud_cascade_delete(self, uow, cmd)
            return _crud_case_type_set_member_without_abac(self, uow, cmd)
        return _crud_case_type_set_member_with_abac(self, uow, cmd)


def _crud_case_type_set_member_without_abac(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    cmd: command.CaseTypeSetMemberCrudCommand,
) -> (
    list[model.CaseTypeSetMember]
    | model.CaseTypeSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """CaseTypeSetMember admin command handling, no ABAC applied."""
    return self.crud(cmd)  # type: ignore[return-value]


def _crud_case_type_set_member_with_abac(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    cmd: command.CaseTypeSetMemberCrudCommand,
) -> (
    list[model.CaseTypeSetMember]
    | model.CaseTypeSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """CaseTypeSetMember user command handling, filtered to visible case types."""
    ref_data_access = get_ref_data_access_from_command(cmd)
    if ref_data_access is None or ref_data_access.is_full_access:
        # Special case: no policy (implies full access) or explicit full access
        return self.crud(cmd)  # type: ignore[return-value]
    access_filter = ref_data_access.get_case_type_filter("case_type_id")
    # No cascade delete to force conscious decision to delete from other models
    return crud_with_access_filter(self, uow, cmd, access_filter)  # type: ignore[return-value]
