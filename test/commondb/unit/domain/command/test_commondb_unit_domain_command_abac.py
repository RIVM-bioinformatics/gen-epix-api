"""Tests for CommonDB unit domain command test_commondb_unit_domain_command_abac."""

from gen_epix.commondb.domain import model
from gen_epix.commondb.domain.command import abac
from gen_epix.commondb.domain.command.base import Command, CrudCommand


def test_retrieve_organizations_under_admin_command_uses_shared_command_base() -> None:
    """Verify expected behavior for retrieve organizations under admin command uses
    shared command base."""
    command = abac.RetrieveOrganizationsUnderAdminCommand()

    assert isinstance(command, Command)
    assert command.user is None


def test_organization_admin_policy_crud_command_targets_policy_model() -> None:
    """Verify expected behavior for organization admin policy crud command targets
    policy model."""
    command_class = abac.OrganizationAdminPolicyCrudCommand

    assert issubclass(command_class, CrudCommand)
    assert command_class.MODEL_CLASS is model.OrganizationAdminPolicy
