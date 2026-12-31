"""Expose seqdb api.router API adapters and request representations."""

# Pylint flags repeated app-specific router registrations; these lists are domain-specific.
# pylint: disable=duplicate-code

from collections.abc import Callable
from typing import Any, NoReturn

from fastapi import APIRouter

from gen_epix.commondb.api.abac import create_abac_endpoints
from gen_epix.commondb.api.auth import create_auth_endpoints
from gen_epix.commondb.api.organization import create_organization_endpoints
from gen_epix.commondb.api.rbac import create_rbac_endpoints
from gen_epix.commondb.api.system import create_system_endpoints
from gen_epix.fastapp import App
from gen_epix.fastapp.api.router import RouterData
from gen_epix.seqdb.api.file import create_file_endpoints
from gen_epix.seqdb.api.model import ApiPermission
from gen_epix.seqdb.api.seq import create_seq_endpoints
from gen_epix.seqdb.domain import command, enum


def create_routers(
    app: App | None = None,
    registered_user_dependency: Callable | None = None,
    new_user_dependency: Callable | None = None,
    idp_user_dependency: Callable | None = None,
    handle_exception: Callable[[str, Any, Exception], NoReturn] | None = None,
    router_kwargs: dict | None = None,
) -> list[APIRouter]:
    """Create the commondb and seqdb routers for an application instance.

    Args:
        app: Application that dispatches endpoint commands.
        registered_user_dependency: Dependency resolving registered users.
        new_user_dependency: Dependency resolving newly registered users.
        idp_user_dependency: Dependency resolving identity-provider users.
        handle_exception: Handler for endpoint command exceptions.
        router_kwargs: Keyword arguments supplied when creating each router.

    Returns:
        Routers configured with commondb and seqdb endpoint factories.
    """
    assert app
    router_kwargs = {} if router_kwargs is None else router_kwargs
    router_data: list[RouterData] = [
        # Common routers
        {
            "name": "auth",
            "create_endpoints_fn": create_auth_endpoints,
            "endpoints_function_kwargs": {"service_type": enum.ServiceType.AUTH},
        },
        {
            "name": "rbac",
            "create_endpoints_fn": create_rbac_endpoints,
            "endpoints_function_kwargs": {"service_type": enum.ServiceType.RBAC},
        },
        {
            "name": "organization",
            "create_endpoints_fn": create_organization_endpoints,
            "endpoints_function_kwargs": {
                "service_type": enum.ServiceType.ORGANIZATION,
                "api_permission_class": ApiPermission,
            },
        },
        {
            "name": "abac",
            "create_endpoints_fn": create_abac_endpoints,
            "endpoints_function_kwargs": {"service_type": enum.ServiceType.ABAC},
        },
        {
            "name": "system",
            "create_endpoints_fn": create_system_endpoints,
            "endpoints_function_kwargs": {
                "service_type": enum.ServiceType.SYSTEM,
                "delete_all_operational_data_command_class": command.DeleteAllOperationalDataCommand,
                "delete_all_ref_data_command_class": command.DeleteAllRefDataCommand,
            },
        },
        # Specific routers
        {
            "name": "seq",
            "create_endpoints_fn": create_seq_endpoints,
        },
        {
            "name": "file",
            "create_endpoints_fn": create_file_endpoints,
        },
    ]
    routers: list[APIRouter] = []
    for curr_router_data in router_data:
        router = APIRouter(tags=[curr_router_data["name"]], **router_kwargs)
        curr_router_data["create_endpoints_fn"](
            router,
            app,
            handle_exception=handle_exception,
            **curr_router_data.get("endpoints_function_kwargs", {}),
        )
        routers.append(router)
    return routers
