"""Define OMOPDB application defaults through the shared configuration system.

`OmopdbAppCfg` supplies OMOPDB-specific service and repository defaults while
delegating settings loading and validation to `AppCfg`.
"""

# Pylint flags repeated per-app configuration structure; each app retains its own settings.
# pylint: disable=duplicate-code

from typing import Any, ClassVar

from gen_epix.commondb.config.cfg import AppCfg
from gen_epix.omopdb.domain import enum as omopdb_enum

_MODULE = "gen_epix.omopdb.services"
_REPO_MODULE = "gen_epix.omopdb.repositories"


class OmopdbAppCfg(AppCfg):
    """AppCfg specialized for the omopdb app.

    Supplies omopdb's app name and enums as constructor defaults, so
    `OmopdbAppCfg()` alone loads omopdb's configuration. `DEFAULT_SETTINGS`
    layers omopdb's own port, service module paths and organization-user
    role, and its one additional domain service (omop), on top of AppCfg's
    own defaults.
    """

    DEFAULT_SETTINGS: ClassVar[dict[str, Any]] = AppCfg.deep_merge(
        AppCfg.DEFAULT_SETTINGS,
        {
            "app": {"port": 8002},
            "service": {
                "abac": {"module": _MODULE},
                "auth": {
                    "module": _MODULE,
                    "props": {"auto_created_user": {"roles": ["OMOPDB_ORG_USER"]}},
                },
                "organization": {"module": _MODULE},
                "rbac": {"module": _MODULE},
                "system": {"module": _MODULE},
                "omop": {"module": _MODULE, "class_name": "OmopService"},
            },
            "repository": {
                "defaults": {"props": {"database": "omopdb"}},
                "abac": {
                    "module": _REPO_MODULE,
                    "class_name": "AbacSARepository",
                },
                "organization": {
                    "module": _REPO_MODULE,
                    "class_name": "OrganizationSARepository",
                },
                "system": {
                    "module": _REPO_MODULE,
                    "class_name": "SystemSARepository",
                },
                "omop": {
                    "module": _REPO_MODULE,
                    "class_name": "OmopSARepository",
                },
            },
        },
    )

    def __init__(
        self,
        app_name_or_enum: str = "OMOPDB",
        service_type_enum: type = omopdb_enum.ServiceType,
        repository_type_enum: type = omopdb_enum.RepositoryType,
        **kwargs: Any,
    ) -> None:
        """Initialize omopdb configuration; see AppCfg.__init__ for all kwargs."""
        super().__init__(
            app_name_or_enum, service_type_enum, repository_type_enum, **kwargs
        )
