"""Request and response models of the omopdb OMOP API.

These models are kept apart from the routes that use them, so that a remote
client can import them without importing the web framework.
"""

from enum import Enum
from uuid import UUID

from pydantic import BaseModel as BaseModel

from gen_epix.fastapp import Permission, PermissionType
from gen_epix.omopdb.domain import DOMAIN, command
from gen_epix.util import copy_model_field

CommandName = Enum("CommandName", {x: x for x in DOMAIN.command_names})  # type:ignore[misc]


class ApiPermission(BaseModel, frozen=True):
    """Represents an OmopDB command permission exposed by organization APIs."""

    command_name: CommandName = (  # pyright: ignore[valid-type]
        copy_model_field(
            Permission,
            "command_name",
            description="Name of the OmopDB command this permission applies to.",
        )
    )
    permission_type: PermissionType = copy_model_field(
        Permission,
        "permission_type",
        description="Operation permitted for the command.",
    )


class RetrievePersonsByIdsRequestBody(BaseModel):
    """Represents unique person identifiers for a full-person retrieval request."""

    person_ids: list[UUID] = copy_model_field(
        command.RetrievePersonsByIdCommand, "person_ids"
    )


class RetrieveSpecimenIdsByCohortIdsRequestBody(BaseModel):
    """Represents cohort identifiers for a cohort-to-specimen retrieval request."""

    cohort_definition_id: UUID = copy_model_field(
        command.RetrieveSpecimenIdsByCohortIdsCommand, "cohort_definition_id"
    )
    cohort_ids: list[UUID] = copy_model_field(
        command.RetrieveSpecimenIdsByCohortIdsCommand, "cohort_ids"
    )
