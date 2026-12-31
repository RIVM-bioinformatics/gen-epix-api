"""Expose the shared organization-administrator policy to OmopDB."""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

from gen_epix.commondb.policies import (
    IsOrganizationAdminPolicy as IsOrganizationAdminPolicy,
)

__all__ = ["IsOrganizationAdminPolicy"]
