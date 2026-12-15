"""Register casedb ABAC endpoints through the shared commondb API adapter."""

from collections.abc import Callable
from typing import Any, NoReturn, cast

from fastapi import APIRouter, FastAPI

from gen_epix.casedb.domain import command, enum, model
from gen_epix.commondb.api.abac import (
    create_abac_endpoints as create_common_abac_endpoints,
)
from gen_epix.commondb.api.exc import handle_command
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.fastapp import App


def create_abac_endpoints(
    router: APIRouter | FastAPI,
    app: App,
    handle_exception: Callable[[str, Any, Exception], NoReturn] | None = None,
    **_kwargs: Any,
) -> None:
    """Register shared ABAC endpoints and casedb reference-access retrieval."""
    create_common_abac_endpoints(
        router=router,
        app=app,
        service_type=enum.ServiceType.ABAC,
        handle_exception=handle_exception,
    )
    app_impl: AppImplDetails = app.impl
    registered_user_dependency = app_impl.registered_user_dependency

    @router.get(
        "/retrieve/ref_data_access",
        operation_id="retrieve__ref_data_access",
        name="Retrieve reference-data access",
        description=command.RetrieveRefDataAccessCommand.__doc__,
    )
    def retrieve__ref_data_access(
        user: registered_user_dependency,  # type: ignore[valid-type]
    ) -> model.RefDataAccess:
        """Return the authenticated user's reference-data access."""
        return cast(
            model.RefDataAccess,
            handle_command(
                app=app,
                user=user,
                exception_code="f72be23b",
                input_handle_exception=handle_exception,
                input_command=command.RetrieveRefDataAccessCommand(user=user),
            ),
        )
