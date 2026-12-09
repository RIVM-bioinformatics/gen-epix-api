# pylint: disable=too-few-public-methods
"""Define the shared result model of trace updates.

Trace fields hold the objects in another app that an object was derived from or
led to, as {linked_object_id: scope_id}, with NULL_ID as the scope of a linked
object without one. They are added to with an add-traces command of the app that
holds the object.
"""

from typing import ClassVar
from uuid import UUID

from pydantic import Field

from gen_epix.commondb.domain.model.base import ModelNoId
from gen_epix.fastapp.domain import Entity


class TraceUpdateResult(ModelNoId):
    """Represents the outcome of an add-traces command, per requested object ID."""

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="trace_update_results",
        persistable=False,
    )
    updated_ids: list[UUID] = Field(
        default_factory=list,
        description="The IDs of the objects whose traces were changed.",
    )
    unchanged_ids: list[UUID] = Field(
        default_factory=list,
        description="The IDs of the objects that already had all the given trace entries.",
    )
    missing_ids: list[UUID] = Field(
        default_factory=list,
        description="The requested IDs for which no object exists. Their traces were not added.",
    )
