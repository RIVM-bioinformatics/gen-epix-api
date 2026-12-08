# pylint: disable=too-few-public-methods
"""Provide the base command for adding entries to trace fields.

An app subclasses it once per model with trace fields, setting the model class
and the names of its trace fields.
"""

from typing import ClassVar, Self
from uuid import UUID

from pydantic import Field, model_validator

from gen_epix.commondb.domain.command.base import Command
from gen_epix.fastapp import Model


class AddTracesCommand(Command):
    """Represents a request to add entries to the trace fields of existing objects.

    Entries are only added: a new linked object ID is added with its scope, and an
    existing one gets the given scope. A linked object without a scope has the
    scope NULL_ID. No entry is removed and no other field is changed. An object ID
    that does not exist is reported in the result, not raised.
    """

    # Must be set in child class
    MODEL_CLASS: ClassVar[type[Model]] = None  # type: ignore[assignment]

    # Must be set in child class: the trace fields of MODEL_CLASS that may be added to
    TRACE_FIELD_NAMES: ClassVar[frozenset[str]] = frozenset()

    traces: dict[UUID, dict[str, dict[UUID, UUID]]] = Field(
        description=r"The trace entries to add, as {object_id: {trace_field_name: {linked_object_id: scope_id}}}, where scope_id is NULL_ID for a linked object without a scope.",
    )

    @model_validator(mode="after")
    def _validate_trace_field_names(self) -> Self:
        """Validate that only the trace fields of the model are added to."""
        invalid_field_names = {
            field_name
            for field_traces in self.traces.values()
            for field_name in field_traces
        } - self.TRACE_FIELD_NAMES
        if invalid_field_names:
            raise ValueError(
                f"Not trace fields of {self.MODEL_CLASS.__name__}: "
                f"{sorted(invalid_field_names)}; "
                f"allowed: {sorted(self.TRACE_FIELD_NAMES)}"
            )
        return self
