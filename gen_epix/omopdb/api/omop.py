"""Transport adapters for OmopDB person upload, retrieval, and CRUD endpoints."""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

from collections.abc import Callable
from typing import Any, NoReturn, cast

from fastapi import APIRouter, FastAPI

from gen_epix.commondb.api.exc import handle_command
from gen_epix.commondb.api.model import AddTracesRequestBody
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.fastapp import App
from gen_epix.fastapp.api.crud_endpoint_generator import CrudEndpointGenerator

# The request and response models stay importable from this module
# pylint: disable=useless-import-alias, unused-import
from gen_epix.omopdb.api.model import (
    RetrievePersonsByIdsRequestBody as RetrievePersonsByIdsRequestBody,
)
from gen_epix.omopdb.api.model import (
    RetrieveSpecimenIdsByCohortIdsRequestBody as RetrieveSpecimenIdsByCohortIdsRequestBody,
)
from gen_epix.omopdb.domain import command, enum, model


def create_omop_endpoints(
    router: APIRouter | FastAPI,
    app: App,
    handle_exception: Callable[[str, Any, Exception], NoReturn] | None = None,
    **_kwargs: Any,
) -> None:
    """Register OMOP upload, retrieval, and generated CRUD transport endpoints."""
    assert handle_exception
    app_impl: AppImplDetails = app.impl
    registered_user_dependency = app_impl.registered_user_dependency

    @router.post(
        "/upload/persons",
        operation_id="upload__persons",
        name="Upload persons",
        description=command.UploadPersonsCommand.__doc__,
    )
    def upload__persons(
        user: registered_user_dependency,  # type: ignore
        cmd: command.UploadPersonsCommand,
    ) -> model.PersonBatchUploadResult:
        """Delegate a person-upload command for the authenticated user."""
        cmd.user = user
        return cast(
            model.PersonBatchUploadResult,
            handle_command(
                app=app,
                user=user,
                exception_code="d98e5b2",
                input_handle_exception=handle_exception,
                input_command=cmd,
            ),
        )

    @router.post(
        "/retrieve/person_ids_by_query",
        operation_id="retrieve__person_ids_by_query",
        name="Retrieve person IDs by query",
        description=command.RetrievePersonsByQueryCommand.__doc__,
    )
    def retrieve__person_ids_by_query(
        user: registered_user_dependency,  # type: ignore
        request_body: model.PersonQuery,
    ) -> model.PersonQueryResult:
        """Delegate a person-query retrieval command for the authenticated user."""
        return cast(
            model.PersonQueryResult,
            handle_command(
                app=app,
                user=user,
                exception_code="93656cdf",
                input_handle_exception=handle_exception,
                input_command=command.RetrievePersonsByQueryCommand(
                    user=user,
                    person_query=request_body,
                ),
            ),
        )

    @router.post(
        "/retrieve/persons_by_ids",
        operation_id="retrieve__persons_by_ids",
        name="Retrieve persons by IDs",
        description=command.RetrievePersonsByIdCommand.__doc__,
    )
    def retrieve__persons_by_ids(
        user: registered_user_dependency,  # type: ignore
        request_body: RetrievePersonsByIdsRequestBody,
    ) -> list[model.FullPerson]:
        """Delegate a full-person retrieval command for the authenticated user."""
        return cast(
            list[model.FullPerson],
            handle_command(
                app=app,
                user=user,
                exception_code="e7f2d91b",
                input_handle_exception=handle_exception,
                input_command=command.RetrievePersonsByIdCommand(
                    user=user,
                    person_ids=request_body.person_ids,
                ),
            ),
        )

    @router.post(
        "/retrieve/specimen_ids_by_cohort_ids",
        operation_id="retrieve__specimen_ids_by_cohort_ids",
        name="Retrieve specimen IDs by cohort IDs",
        description=command.RetrieveSpecimenIdsByCohortIdsCommand.__doc__,
    )
    def retrieve__specimen_ids_by_cohort_ids(
        user: registered_user_dependency,  # type: ignore
        request_body: RetrieveSpecimenIdsByCohortIdsRequestBody,
    ) -> model.SpecimenIdsByCohortResult:
        """Delegate a cohort specimen-ID retrieval command for the user."""
        return cast(
            model.SpecimenIdsByCohortResult,
            handle_command(
                app=app,
                user=user,
                exception_code="fac4d7a7",
                input_handle_exception=handle_exception,
                input_command=command.RetrieveSpecimenIdsByCohortIdsCommand(
                    user=user,
                    cohort_definition_id=request_body.cohort_definition_id,
                    cohort_ids=request_body.cohort_ids,
                ),
            ),
        )

    @router.post(
        "/add/cohort_traces",
        operation_id="add__cohort_traces",
        name="Add cohort traces",
        description=command.AddCohortTracesCommand.__doc__,
    )
    async def add__cohort_traces(
        user: registered_user_dependency,  # type: ignore
        request_body: AddTracesRequestBody,
    ) -> model.TraceUpdateResult:
        """Delegate an add-cohort-traces command for the user."""
        return cast(
            model.TraceUpdateResult,
            handle_command(
                app=app,
                user=user,
                exception_code="9b41e6f2",
                input_handle_exception=handle_exception,
                input_command=command.AddCohortTracesCommand(
                    user=user, traces=request_body.traces
                ),
            ),
        )

    @router.post(
        "/add/specimen_traces",
        operation_id="add__specimen_traces",
        name="Add specimen traces",
        description=command.AddSpecimenTracesCommand.__doc__,
    )
    async def add__specimen_traces(
        user: registered_user_dependency,  # type: ignore
        request_body: AddTracesRequestBody,
    ) -> model.TraceUpdateResult:
        """Delegate an add-specimen-traces command for the user."""
        return cast(
            model.TraceUpdateResult,
            handle_command(
                app=app,
                user=user,
                exception_code="c7e2045a",
                input_handle_exception=handle_exception,
                input_command=command.AddSpecimenTracesCommand(
                    user=user, traces=request_body.traces
                ),
            ),
        )

    # CRUD
    crud_endpoint_sets = CrudEndpointGenerator.create_crud_endpoint_set_for_domain(
        app,
        service_type=enum.ServiceType.OMOP,
        user_dependency=registered_user_dependency,
    )
    CrudEndpointGenerator.generate_endpoints(
        router, crud_endpoint_sets, handle_exception
    )
