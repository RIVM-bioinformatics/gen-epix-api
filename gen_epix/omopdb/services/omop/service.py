"""Concrete OmopDB command service delegating to upload and retrieval workflows."""

from typing import Any

from gen_epix.commondb.services.traceback import TracebackHandler
from gen_epix.fastapp import BaseUnitOfWork, CrudCommand
from gen_epix.fastapp.domain import Link
from gen_epix.omopdb.domain import command, model
from gen_epix.omopdb.services.omop.base import BaseOmopService
from gen_epix.omopdb.services.omop.retrieve_person import (
    omop_service_retrieve_persons_by_id,
    omop_service_retrieve_persons_by_query,
)
from gen_epix.omopdb.services.omop.upload import omop_service_upload_persons


class OmopService(BaseOmopService):
    """Encapsulates handling of OMOP person-upload and person-retrieval commands.

    CRUD updates keep the stored trace fields of cohorts and specimens.
    """

    def crud_repository(
        self,
        uow: BaseUnitOfWork,
        cmd: CrudCommand,
        links: dict[int, Link] | None = None,
    ) -> Any:
        """Keep the stored traces on a CRUD update of cohorts and specimens, then run the CRUD.

        See `TracebackHandler.keep_stored_traces`.
        """
        if isinstance(cmd, command.CohortCrudCommand):
            TracebackHandler.keep_stored_traces(self, uow, cmd, ["casedb_case_trace"])
        elif isinstance(cmd, command.SpecimenCrudCommand):
            TracebackHandler.keep_stored_traces(self, uow, cmd, ["seqdb_sample_trace"])
        return super().crud_repository(uow, cmd, links=links)

    def upload_persons(
        self, cmd: command.UploadPersonsCommand
    ) -> model.PersonBatchUploadResult:
        """Upload the person batch carried by the command."""
        return omop_service_upload_persons(self, cmd)

    def retrieve_persons_by_id(
        self, cmd: command.RetrievePersonsByIdCommand
    ) -> list[model.FullPerson]:
        """Retrieve full persons identified by the command."""
        return omop_service_retrieve_persons_by_id(self, cmd)

    def retrieve_persons_by_query(
        self, cmd: command.RetrievePersonsByQueryCommand
    ) -> model.PersonQueryResult:
        """Retrieve persons matching the command query."""
        return omop_service_retrieve_persons_by_query(self, cmd)
