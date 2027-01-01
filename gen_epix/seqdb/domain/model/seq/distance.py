"""Define seqdb domain models for domain.model.seq.distance."""

import json
from typing import ClassVar, Self
from uuid import UUID

from pydantic import Field, model_validator

from gen_epix.commondb.domain.model.base import Model
from gen_epix.etl.model import LoadResult
from gen_epix.fastapp.domain import Entity, create_keys, create_links
from gen_epix.seqdb.domain import enum
from gen_epix.seqdb.domain.model.seq.base import ContentMixin
from gen_epix.seqdb.domain.model.seq.profile import NULL_ID, SeqProfile
from gen_epix.seqdb.domain.model.seq.protocol import HasProtocolMixin, Protocol
from gen_epix.seqdb.domain.model.seq.sample import HasSampleMixin, Sample


class BasicSeqDistance(Model):
    """Represents one sparse distance row keyed by source and target IDs."""

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="basic_seq_distances", persistable=False
    )
    id: UUID = Field(description="The source ID.")
    distances: dict[UUID, float] = Field(
        description="Distances keyed by target ID. Missing distances imply that they are above the maximum stored distance."
    )


class SeqDistance(
    Model, HasSampleMixin, HasProtocolMixin, ContentMixin[enum.SeqDistanceFormat]
):
    """Represents profile-to-profile distances produced by a protocol.

    Model validation: The content must encode a JSON profile-distance map in
    ``PROFILE_DISTANCE_MAP`` format. Validation resets ``content_hash`` to its
    required sentinel because this model does not use content hashes.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="seq_distances",
        table_name="seq_distance",
        persistable=True,
        keys=create_keys(
            {
                1: (
                    "protocol_id",
                    "seq_profile_id",
                )
            }
        ),
        links=create_links(
            {
                1: (
                    "sample_id",
                    Sample,
                    "sample",
                ),
                2: (
                    "protocol_id",
                    Protocol,
                    "protocol",
                ),
                3: (
                    "seq_profile_id",
                    SeqProfile,
                    "seq_profile",
                ),
            }
        ),
    )

    seq_profile_id: UUID = Field(
        description="The unique identifier for the sequence profile.",
    )
    seq_profile: SeqProfile | None = Field(
        default=None,
        description="The sequence profile.",
    )
    content_hash: UUID = Field(
        default=NULL_ID,
        description="The content hash is not used for this model, but is required by the ContentMixin. It is set to a default value and not validated against the content.",
    )

    @model_validator(mode="after")
    def _validate_content(self) -> Self:
        """Validate the profile-distance-map content and reset its unused hash."""
        self.content_hash = NULL_ID
        self.get_profile_distance_map()  # This will raise an error if the content is not a valid profile distance map
        return self

    def get_profile_distance_map(self) -> dict[UUID, float]:
        """Decode the stored JSON profile-distance map.

        Returns:
            Distances keyed by sequence-profile identifier.

        Raises:
            ValueError: If the content uses an unsupported sequence-distance format.
            json.JSONDecodeError: If the content is not valid JSON.
            ValueError: If a JSON map key is not a valid UUID.
        """
        if self.format != enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP:
            raise ValueError(f"Unsupported format: {self.format}")
        content_dict = json.loads(self.content)
        return {UUID(x): y for x, y in content_dict.items()}


# Preserve the SeqDistance wire contract and its inherited content validators.
class FilteredSeqDistance(SeqDistance):  # pylint: disable=too-many-ancestors
    """Represents a QC-filtered response without changing the stored row."""

    NAME: ClassVar = "FilteredSeqDistance"
    ENTITY: ClassVar = Entity(
        snake_case_plural_name="filtered_seq_distances", persistable=False
    )
    is_qc_excluded: bool = Field(
        description="Whether the source profile failed the requested QC filter."
    )


class CalculateSeqDistancesEtlResult(LoadResult):
    """Represents the result of calculating sequence distances during upload.

    Distances may be calculated between existing and new profiles or among new
    profiles. The ``seq_distance_profile_id`` identifies the profile containing
    these distances, such as an AlleleProfile or MlvaProfile.

    """

    RESULT_ID: ClassVar[str] = "6e359c57"
    ENTITY: ClassVar = Entity(persistable=False)
    NAME: ClassVar = "CalculateSeqDistancesResult"

    # TODO: 3034 since profiles of different types and subtypes (locus set, ref seq) can be provided, there can be many different distance profiles that are relevant. TBD how to handle this in the result.
    seq_distance_profile_id: UUID = Field(
        description="The UUID of the sequence distance profile that contains the calculated distances.",
    )
