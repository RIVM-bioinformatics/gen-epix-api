"""Implement seqdb authorization policy behavior for policies.read_user_policy."""

from typing import Any

from gen_epix.commondb.policies import ReadUserPolicy as CommonReadUserPolicy
from gen_epix.seqdb.domain import command
from gen_epix.seqdb.domain.policy import PermissionManager
from gen_epix.seqdb.domain.service import BaseAbacService


class ReadUserPolicy(CommonReadUserPolicy):
    # Policy hooks are optional; subclasses override only the hooks they need.
    # pylint: disable=abstract-method
    """Encapsulates authorizing user reads with seqdb roles and organization-admin commands."""

    def __init__(
        self,
        abac_service: BaseAbacService,
        **kwargs: Any,
    ):
        """Configure the shared policy with seqdb authorization dependencies."""
        super().__init__(
            abac_service,
            role_map=PermissionManager.get_role_map(),
            organization_admin_policy_crud_command_class=command.OrganizationAdminPolicyCrudCommand,
            **kwargs,
        )
