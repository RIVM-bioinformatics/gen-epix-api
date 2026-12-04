"""Define seqdb domain models for domain.model.seq.sample."""

import json
from typing import Annotated, Any, ClassVar
from uuid import UUID

from pydantic import Field, field_serializer, field_validator, model_validator

from gen_epix.commondb.domain.model.base import Model
from gen_epix.commondb.domain.model.organization import BaseIdentifier, DataCollection
from gen_epix.fastapp.domain import Entity, create_keys
from gen_epix.fastapp.domain.util import create_links


class Sample(Model):
    """Represents the original physical sample used for measurements.

    Measurements may be performed directly on the sample or through derived
    samples. Derived samples such as cultures or sequencing library preparations
    are not modelled.

    Model validation: Codes are stripped of surrounding whitespace. Properties may
    be supplied as JSON and are normalized to a dictionary.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="samples",
        table_name="sample",
        persistable=True,
        links=create_links(
            {
                1: (
                    "created_in_data_collection_id",
                    DataCollection,
                    "created_in_data_collection",
                ),
            }
        ),
    )
    created_in_data_collection_id: UUID = Field(
        description="The ID of the data collection where the sample was created. FOREIGN KEY",
    )
    created_in_data_collection: DataCollection | None = Field(
        default=None, description="The data collection where the sample was created"
    )
    code: str | None = Field(
        default=None,
        max_length=255,
        description="A code for the sample for further reference",
    )
    props: dict[str, str | int | float | None] = Field(
        default_factory=dict, description="The properties of the sample."
    )
    omopdb_specimen_trace: dict[UUID, UUID | None] = Field(
        default_factory=dict,
        description=r"The omopdb specimen(s) that are the same physical sample as this sample, as {specimen_id: person_id}. Used to trace the sample back to omopdb; the specimens trace forward through Specimen.seqdb_sample_trace. None values are retained as null, and UUID keys and values are serialized as strings.",
    )
    casedb_case_trace: dict[UUID, UUID | None] = Field(
        default_factory=dict,
        description=r"The casedb case(s) derived from this sample, as {case_id: case_type_id}. Used to trace the sample forward to casedb; the cases trace back through Case.seqdb_sample_trace. None values are retained as null, and UUID keys and values are serialized as strings.",
    )

    @field_validator("omopdb_specimen_trace", "casedb_case_trace", mode="before")
    @classmethod
    def _validate_trace(cls, value: Any) -> Any:
        """Read a missing (NULL) trace as an empty one."""
        return {} if value is None else value

    @field_serializer("omopdb_specimen_trace", "casedb_case_trace", mode="plain")
    def _serialize_trace(self, value: dict[UUID, UUID | None]) -> dict[str, str | None]:
        """Serialize trace UUID keys and non-null values as strings."""
        return {str(x): None if y is None else str(y) for x, y in value.items()}

    @model_validator(mode="before")
    def _validate_model(cls, values: dict) -> dict:
        """Normalize the sample code and JSON-encoded properties."""
        # Strip code of whitespace
        code = values.get("code")
        if isinstance(code, str):
            values["code"] = code.strip()
        # Ensure props is a dict
        props = values.get("props")
        if isinstance(props, str):
            values["props"] = json.loads(props)
        elif props is None:
            values["props"] = {}
        return values


class HasSampleMixin:
    """Encapsulates sample relationship fields for models derived from a sample."""

    # Annotation-only: an assigned Field lingers as class attr -> pydantic shadow warning
    sample_id: Annotated[
        UUID,
        Field(
            description="The unique identifier for the sample from which these results were obtained. FOREIGN KEY"
        ),
    ]
    sample: Annotated[Sample | None, Field(default=None, description="The sample.")]


class SampleDataCollectionLink(Model):
    """Represents a sample's membership in a data collection.

    A sample can be part of multiple data collections.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="sample_data_collection_links",
        table_name="sample_data_collection_link",
        persistable=True,
        keys=create_keys({1: ("sample_id", "data_collection_id")}),
        links=create_links(
            {
                1: ("sample_id", Sample, "sample"),
                2: (
                    "data_collection_id",
                    DataCollection,
                    "data_collection",
                ),
            }
        ),
    )
    sample_id: UUID = Field(
        description="The unique identifier for the sample. FOREIGN KEY"
    )
    sample: Sample | None = Field(default=None, description="The sample.")
    data_collection_id: UUID = Field(
        description="The unique identifier for the data collection. FOREIGN KEY"
    )
    data_collection: DataCollection | None = Field(
        default=None, description="The data collection."
    )


class SampleIdentifier(BaseIdentifier):
    """Represents an external identifier associated with a sample."""

    ENTITY: ClassVar = BaseIdentifier.create_entity(
        Sample,
        snake_case_plural_name="sample_identifiers",
        table_name="sample_identifier",
    )
    NAME: ClassVar = "SampleIdentifier"
    MODEL_CLASS: ClassVar = Sample
