"""Register casedb geography CRUD endpoints with the shared API generator."""

from collections.abc import Callable
from typing import Any, NoReturn

from fastapi import APIRouter, FastAPI

from gen_epix.casedb.domain import enum
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.fastapp import App
from gen_epix.fastapp.api import CrudEndpointGenerator


def create_geo_endpoints(
    router: APIRouter | FastAPI,
    app: App,
    handle_exception: Callable[[str, Any, Exception], NoReturn] | None = None,
    **_kwargs: Any,
) -> None:
    """Register geography CRUD endpoints on the given router.

    Args:
        router: Router or application receiving the endpoints.
        app: Application whose `impl` provides the registered-user dependency.
        handle_exception: Callback used by generated endpoints to translate
            exceptions. Required.
        **kwargs: Accepted for router-factory compatibility; ignored.
    """
    assert handle_exception
    app_impl: AppImplDetails = app.impl
    registered_user_dependency = app_impl.registered_user_dependency

    # CRUD
    crud_endpoint_sets = CrudEndpointGenerator.create_crud_endpoint_set_for_domain(
        app,
        service_type=enum.ServiceType.GEO,
        user_dependency=registered_user_dependency,
    )
    CrudEndpointGenerator.generate_endpoints(
        router, crud_endpoint_sets, handle_exception
    )
