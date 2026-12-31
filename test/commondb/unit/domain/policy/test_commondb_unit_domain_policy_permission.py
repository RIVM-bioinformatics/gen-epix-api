"""Tests for CommonDB unit domain policy test_commondb_unit_domain_policy_permission."""

from enum import Enum

from gen_epix.commondb.domain import command
from gen_epix.commondb.domain.enum import Role, RoleSet
from gen_epix.commondb.domain.policy.permission import PermissionManager
from gen_epix.fastapp import PermissionType, PermissionTypeSet


class _DomainRole(Enum):
    ROOT = "DOMAIN_ROOT"
    APP_ADMIN = "DOMAIN_APP_ADMIN"
    ORG_ADMIN = "DOMAIN_ORG_ADMIN"
    REFDATA_ADMIN = "DOMAIN_REFDATA_ADMIN"
    ORG_USER = "DOMAIN_ORG_USER"
    GUEST = "DOMAIN_GUEST"
    ANALYST = "DOMAIN_ANALYST"


def test_map_from_common_role_permission_sets_maps_roles_and_commands() -> None:
    """Verify expected behavior for map from common role permission sets maps roles
    and commands."""
    common_role_enum_map = {
        role: _DomainRole[role.name] for role in Role if role.name != "ROLE1"
    }
    command_map = {command.OrganizationCrudCommand: command.RetrieveLicensesCommand}

    mapped = PermissionManager.map_from_common_role_permission_sets(
        common_role_enum_map, command_map
    )

    assert (
        command.RetrieveLicensesCommand,
        PermissionTypeSet.CU,
    ) in mapped[_DomainRole.APP_ADMIN]
    assert (
        command.OrganizationSetCrudCommand,
        PermissionTypeSet.CU,
    ) in mapped[_DomainRole.APP_ADMIN]
    assert (
        command.OrganizationCrudCommand,
        PermissionTypeSet.CU,
    ) not in mapped[_DomainRole.APP_ADMIN]


def test_map_from_common_role_hierarchy_maps_every_role_and_subrole() -> None:
    """Verify expected behavior for map from common role hierarchy maps every role
    and subrole."""
    common_role_enum_map = {
        role: _DomainRole[role.name] for role in Role if role.name != "ROLE1"
    }

    mapped = PermissionManager.map_from_common_role_hierarchy(common_role_enum_map)

    assert mapped == {
        _DomainRole.ROOT: {
            _DomainRole.APP_ADMIN,
            _DomainRole.ORG_ADMIN,
            _DomainRole.REFDATA_ADMIN,
            _DomainRole.ORG_USER,
            _DomainRole.GUEST,
        },
        _DomainRole.APP_ADMIN: {
            _DomainRole.ORG_ADMIN,
            _DomainRole.REFDATA_ADMIN,
            _DomainRole.ORG_USER,
            _DomainRole.GUEST,
        },
        _DomainRole.ORG_ADMIN: {_DomainRole.ORG_USER, _DomainRole.GUEST},
        _DomainRole.REFDATA_ADMIN: {_DomainRole.GUEST},
        _DomainRole.ORG_USER: {_DomainRole.GUEST},
        _DomainRole.GUEST: set(),
    }


def test_get_role_map_includes_mapped_common_and_extra_domain_roles() -> None:
    """Verify expected behavior for get role map includes mapped common and extra
    domain roles."""

    class DomainPermissionManager(PermissionManager):
        """Support tests involving domain role generator."""

        COMMON_ROLE_ENUM_MAP = {Role.GUEST: _DomainRole.GUEST}

    assert DomainPermissionManager.get_role_map() == {
        Role.GUEST: "DOMAIN_GUEST",
        _DomainRole.ROOT: "DOMAIN_ROOT",
        _DomainRole.APP_ADMIN: "DOMAIN_APP_ADMIN",
        _DomainRole.ORG_ADMIN: "DOMAIN_ORG_ADMIN",
        _DomainRole.REFDATA_ADMIN: "DOMAIN_REFDATA_ADMIN",
        _DomainRole.ORG_USER: "DOMAIN_ORG_USER",
        _DomainRole.ANALYST: "DOMAIN_ANALYST",
    }


def test_get_role_set_map_maps_common_and_extra_role_sets() -> None:
    """Verify expected behavior for get role set map maps common and extra role sets."""

    class DomainRoleSet(Enum):
        """Support tests involving domain role set."""

        ANALYSTS = frozenset({_DomainRole.ANALYST})

    class DomainPermissionManager(PermissionManager):
        """Support tests involving domain role generator."""

        COMMON_ROLE_ENUM_MAP = {Role.GUEST: _DomainRole.GUEST}
        EXTRA_ROLE_SET_MAP = {
            DomainRoleSet.ANALYSTS: {_DomainRole.ANALYST},
        }

    mapped = DomainPermissionManager.get_role_set_map()

    assert mapped[RoleSet.ALL] == frozenset(
        {
            "COMMONDB_ROOT",
            "COMMONDB_APP_ADMIN",
            "COMMONDB_ORG_ADMIN",
            "COMMONDB_REFDATA_ADMIN",
            "COMMONDB_ORG_USER",
            "DOMAIN_GUEST",
        }
    )
    assert mapped[DomainRoleSet.ANALYSTS] == frozenset({"DOMAIN_ANALYST"})


def test_get_role_permissions_map_indexes_expanded_permissions_by_role_value() -> None:
    """Verify expected behavior for get role permissions map indexes expanded
    permissions by role value."""
    mapped = PermissionManager.get_role_permissions_map()

    assert set(mapped) == {role.value for role in PermissionManager.ROLE_PERMISSIONS}
    assert (
        command.OrganizationCrudCommand,
        PermissionType.UPDATE,
    ) in mapped[Role.APP_ADMIN.value]


def test_no_rbac_permissions_include_public_and_onboarding_commands() -> None:
    """Verify expected behavior for no rbac permissions include public and onboarding
    commands."""
    assert {
        (command.RegisterInvitedUserCommand, PermissionType.EXECUTE),
        (command.GetIdentityProvidersCommand, PermissionType.EXECUTE),
        (command.RetrieveOutagesCommand, PermissionType.EXECUTE),
        (command.RetrieveLicensesCommand, PermissionType.EXECUTE),
        (command.RetrieveFeatureFlagsCommand, PermissionType.EXECUTE),
    } <= PermissionManager.NO_RBAC_PERMISSIONS
