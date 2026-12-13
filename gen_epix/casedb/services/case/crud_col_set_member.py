"""Handle column-set-member CRUD through the case service.

The command handler delegates persistence to ``BaseCaseService`` and filters
member reads to accessible columns.
"""

# These parallel CRUD handlers intentionally keep their dispatch flow explicit.
# pylint: disable=duplicate-code

from uuid import UUID

from gen_epix.casedb.domain import command, model
from gen_epix.casedb.policies.pdp import PolicyDecisionPoint
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.casedb.services.case.crud_common import (
    _crud_cascade_delete,
    _verify_is_read_operation,
    crud_with_access_filter,
)
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork


def case_service_crud_col_set_member(
    self: BaseCaseService, cmd: command.ColSetMemberCrudCommand
) -> (
    list[model.ColSetMember]
    | model.ColSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """Run a ColSetMember CRUD command in a case-service unit of work.

    Cascade deletion is reserved for users exempt from reference-data ABAC.

    Args:
        self: Case service handling the command.
        cmd: CRUD command for ColSetMember entities.

    Returns:
        The result produced by the service's CRUD handler.

    Raises:
        AssertionError: If the command has no authenticated user.
    """
    with self.repository.uow() as uow:
        assert cmd.user is not None
        pdp: PolicyDecisionPoint = self.app.pdp  # type: ignore[assignment]
        if pdp.is_exempted(cmd):
            _crud_cascade_delete(self, uow, cmd)
            return _crud_col_set_member_without_abac(self, cmd)
        return _crud_col_set_member_with_abac(self, uow, cmd)


def _crud_col_set_member_without_abac(
    self: BaseCaseService, cmd: command.ColSetMemberCrudCommand
) -> (
    list[model.ColSetMember]
    | model.ColSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """ColSetMember admin command handling, no ABAC applied."""
    return self.crud(cmd)  # type: ignore[return-value]


def _crud_col_set_member_with_abac(
    self: BaseCaseService,
    uow: BaseUnitOfWork,
    cmd: command.ColSetMemberCrudCommand,
) -> (
    list[model.ColSetMember]
    | model.ColSetMember
    | list[UUID]
    | UUID
    | list[bool]
    | bool
    | None
):
    """ColSetMember user command handling, filtered to accessible Cols."""
    _verify_is_read_operation(cmd)
    pdp: PolicyDecisionPoint = self.app.pdp  # type: ignore[assignment]
    access_filter = pdp.get_col_id_filter(cmd, col_id_field_name="col_id")
    return crud_with_access_filter(self, uow, cmd, access_filter)  # type: ignore[return-value]
