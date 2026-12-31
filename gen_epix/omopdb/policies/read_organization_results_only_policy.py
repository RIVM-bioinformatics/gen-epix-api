"""Configure organization-scoped result reads for OmopDB commands."""

from typing import Any

from gen_epix.commondb.domain.service import BaseAbacService
from gen_epix.commondb.policies import (
    ReadOrganizationResultsOnlyPolicy as CommonReadOrganizationResultsOnlyPolicy,
)


class ReadOrganizationResultsOnlyPolicy(CommonReadOrganizationResultsOnlyPolicy):
    # Policy hooks are optional; subclasses override only the hooks they need.
    # pylint: disable=abstract-method

    # Pylint flags app-specific policy subclasses; retain each domain's command classes.
    # pylint: disable=duplicate-code
    """Encapsulates OmopDB restrictions on organization-scoped shared result reads."""

    def __init__(
        self,
        abac_service: BaseAbacService,
        **kwargs: Any,
    ):
        """Initialize organization-scoped command metadata for OmopDB."""
        super().__init__(
            abac_service,
            **kwargs,
        )
        self.has_organization_id_attr_command_classes.update(set())
        self.has_user_id_attr_command_classes.update(set())
