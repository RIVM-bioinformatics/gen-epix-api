"""Request model of the add-traces endpoints of the apps.

Kept apart from the routes that use it, so that a remote client can import it
without importing the web framework.
"""

from uuid import UUID

from pydantic import BaseModel as PydanticBaseModel

from gen_epix.commondb.domain.command.trace import AddTracesCommand
from gen_epix.util import copy_model_field


class AddTracesRequestBody(PydanticBaseModel):
    """Represents the trace entries to add, per object ID and trace field."""

    traces: dict[UUID, dict[str, dict[UUID, UUID | None]]] = copy_model_field(
        AddTracesCommand, "traces"
    )
