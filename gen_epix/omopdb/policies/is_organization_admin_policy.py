"""Expose the shared organization-administrator policy to OmopDB."""

from gen_epix.commondb.policies import (
    IsOrganizationAdminPolicy as IsOrganizationAdminPolicy,
)

__all__ = ["IsOrganizationAdminPolicy"]
