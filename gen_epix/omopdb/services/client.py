"""HTTP client adapter for invoking OmopDB commands in a remote application."""

from typing import Any

from gen_epix.commondb.services import CommondbClient as CommondbClient
from gen_epix.fastapp.enum import HttpMethod
from gen_epix.fastapp.model import Command
from gen_epix.omopdb import api
from gen_epix.omopdb.domain import DOMAIN, command, model


class OmopdbClient(CommondbClient):
    """Encapsulates routing of supported OmopDB commands to their remote HTTP endpoints."""

    DEFAULT_ROUTE_PREFIX = "/v1"

    DEFAULT_OAUTH_TOKEN_REFRESH_MARGIN = 60  # seconds

    ROUTE_MAP: dict[type[Command], str] = {
        command.DeleteAllOperationalDataCommand: "/operational_data",
        command.DeleteAllRefDataCommand: "/ref_data",
        command.UploadPersonsCommand: "/upload/persons",
        command.RetrievePersonsByQueryCommand: "/retrieve/person_ids_by_query",
        command.RetrievePersonsByIdCommand: "/retrieve/persons_by_ids",
        command.RetrieveSpecimenIdsByCohortIdsCommand: (
            "/retrieve/specimen_ids_by_cohort_ids"
        ),
        command.RetrieveCohortIdsBySpecimenIdsCommand: (
            "/retrieve/cohort_ids_by_specimen_ids"
        ),
        command.AddCohortTracesCommand: "/add/cohort_traces",
        command.AddSpecimenTracesCommand: "/add/specimen_traces",
    }

    DEFAULT_HTTP_TIMEOUTS: dict[type[Command], float] = {
        command.DeleteAllOperationalDataCommand: 300.0,
        command.DeleteAllRefDataCommand: 300.0,
        command.UploadPersonsCommand: 45.0,
        command.RetrievePersonsByIdCommand: 45.0,
        command.RetrievePersonsByQueryCommand: 45.0,
        command.RetrieveSpecimenIdsByCohortIdsCommand: 45.0,
        command.RetrieveCohortIdsBySpecimenIdsCommand: 45.0,
        command.AddCohortTracesCommand: 45.0,
        command.AddSpecimenTracesCommand: 45.0,
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """Register remote OmopDB routes and command handlers."""
        super().__init__(DOMAIN, *args, **kwargs)

        # Register routes
        for cmd_class, route in self.ROUTE_MAP.items():
            self.register_route(cmd_class, route)
        # Register handlers
        self.register_handler(
            command.UploadPersonsCommand,
            self.upload_persons,
        )
        self.register_handler(
            command.RetrievePersonsByQueryCommand,
            self.retrieve_persons_by_query,
        )
        self.register_handler(
            command.RetrievePersonsByIdCommand,
            self.retrieve_persons_by_id,
        )
        self.register_handler(
            command.RetrieveSpecimenIdsByCohortIdsCommand,
            self.retrieve_specimen_ids_by_cohort_ids,
        )
        self.register_handler(
            command.RetrieveCohortIdsBySpecimenIdsCommand,
            self.retrieve_cohort_ids_by_specimen_ids,
        )
        self.register_handler(command.AddCohortTracesCommand, self.add_traces)
        self.register_handler(command.AddSpecimenTracesCommand, self.add_traces)

    def upload_persons(
        self,
        cmd: command.UploadPersonsCommand,
    ) -> model.PersonBatchUploadResult:
        """Upload a batch of persons."""
        response_body: dict[str, Any] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=cmd,
            exclude={"user"},
        )
        return model.PersonBatchUploadResult(**response_body)

    def retrieve_persons_by_query(
        self,
        cmd: command.RetrievePersonsByQueryCommand,
    ) -> model.PersonQueryResult:
        """Retrieve persons matching the given query."""
        response_body: dict[str, Any] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=cmd.person_query,
        )
        return model.PersonQueryResult(**response_body)

    def retrieve_persons_by_id(
        self,
        cmd: command.RetrievePersonsByIdCommand,
    ) -> list[model.FullPerson]:
        """Retrieve full person records by their IDs."""
        request_body = api.RetrievePersonsByIdsRequestBody(
            person_ids=cmd.person_ids,
        )
        response_body: list[dict[str, Any]] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=request_body,
        )
        return [model.FullPerson(**person) for person in response_body]

    def retrieve_specimen_ids_by_cohort_ids(
        self,
        cmd: command.RetrieveSpecimenIdsByCohortIdsCommand,
    ) -> model.SpecimenIdsByCohortResult:
        """Retrieve specimen IDs for the given cohort IDs."""
        request_body = api.RetrieveSpecimenIdsByCohortIdsRequestBody(
            cohort_definition_id=cmd.cohort_definition_id,
            cohort_ids=cmd.cohort_ids,
        )
        response_body: dict[str, Any] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=request_body,
        )
        return model.SpecimenIdsByCohortResult(**response_body)

    def retrieve_cohort_ids_by_specimen_ids(
        self,
        cmd: command.RetrieveCohortIdsBySpecimenIdsCommand,
    ) -> model.CohortIdsBySpecimenResult:
        """Retrieve cohort IDs for the given specimen IDs."""
        request_body = api.RetrieveCohortIdsBySpecimenIdsRequestBody(
            specimen_ids=cmd.specimen_ids,
            cohort_definition_id=cmd.cohort_definition_id,
        )
        response_body: dict[str, Any] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=request_body,
        )
        return model.CohortIdsBySpecimenResult(**response_body)

    def add_traces(
        self,
        cmd: command.AddCohortTracesCommand | command.AddSpecimenTracesCommand,
    ) -> model.TraceUpdateResult:
        """Add trace entries to cohorts or specimens."""
        request_body = api.AddTracesRequestBody(traces=cmd.traces)
        response_body: dict[str, Any] = self.request(  # type: ignore[assignment]
            cmd,
            HttpMethod.POST,
            model=request_body,
        )
        return model.TraceUpdateResult(**response_body)
