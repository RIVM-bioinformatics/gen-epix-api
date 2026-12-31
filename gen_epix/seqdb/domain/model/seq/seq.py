"""Define seqdb domain models for domain.model.seq.seq."""

import hashlib
import json
from functools import cached_property
from typing import Annotated, Any, ClassVar, Self
from uuid import UUID

from pydantic import (
    Field,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model import Model
from gen_epix.commondb.domain.model.base import Model, validate_int_enum_value_or_none
from gen_epix.commondb.domain.model.organization import BaseIdentifier
from gen_epix.fastapp import Entity
from gen_epix.fastapp.domain import Entity, create_keys, create_links
from gen_epix.fastapp.domain.util import create_multi_links
from gen_epix.seqdb.domain import enum
from gen_epix.seqdb.domain.model.file import File
from gen_epix.seqdb.domain.model.seq.base import BaseSeq, QualityMixin
from gen_epix.seqdb.domain.model.seq.protocol import Protocol
from gen_epix.seqdb.domain.model.seq.reads import ReadSet
from gen_epix.seqdb.domain.model.seq.ref_seq import RefSeq
from gen_epix.seqdb.domain.model.seq.sample import HasSampleMixin, Sample


class Contig(BaseSeq, QualityMixin):
    """Represents a contiguous DNA sequence. Any IUPAC ambiguity codes are allowed in the sequence.

    A contig is not persistable on its own, but is meant to be part of other objects
    through composition.

    A contig has an id that is equal to the hash code that uniquely identifies it
    based on its sequence.

    A contig is immutable: once created, it cannot be updated. As such,
    contig IDs can safely be referenced in other models and outside of the application.

    Model serialization: Contig identifiers are emitted as strings.
    """

    NAME: ClassVar = "Contig"

    @field_serializer("id", mode="plain")
    def _serialize_id(self, value: UUID | None) -> str | None:
        """Serialize a contig identifier as a string when present."""
        if isinstance(value, UUID):
            return str(value)
        return value


class Seq(Model, HasSampleMixin, QualityMixin):
    """Represents a DNA sequence made up of one or more contigs.

    A sequence typically represents an assembled genome or part of one.

    The actual sequence data need not be provided on creation of this instance, to
    allow for deferred upload and processing of the sequence data. The is_available
    property can be used to check whether the sequence data have been processed and
    added to the sequence as contigs.

    A sequence that is available, is also immutable: once created and the contigs have
    been added, it cannot be deleted or semantically updated. As such, sequence IDs can
    safely be referenced in other models and outside of the application. The
    representation of the contigs that make up the sequence may still be updated to e.g.
    optimize storage or performance, but the actual sequence data will not change.

    The sequence hash of the sequence can be computed outside of the application as
    well,  based on the sorted sequence hashes of the contigs that make up the
    sequence, thereby providing an easy way to search for existing exactly matching
    sequences.

    Model validation: File links require a format and default missing compression;
    URI and file links are mutually exclusive. Paired read-set IDs must be distinct,
    contigs must be unique, and their hashes derive the sequence hash.

    Model serialization: Contigs are emitted as a JSON list of model representations.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="seqs",
        table_name="seq",
        persistable=True,
        keys=create_keys(
            {
                1: ("sample_id", "read_set_id", "read_set2_id", "protocol_id"),
            }
        ),
        links=create_links(
            {
                1: ("sample_id", Sample, "sample"),
                2: ("file_id", File, "file"),
                3: ("read_set_id", ReadSet, "read_set"),
                4: ("read_set2_id", ReadSet, "read_set2"),
                5: ("protocol_id", Protocol, "protocol"),
            }
        ),
        # TODO: validate MultiLink fields during entity construction
        multi_links=create_multi_links([("contigs", RefSeq)]),
    )
    code: str | None = Field(
        default=None,
        max_length=255,
        description="A code for the seq for further reference",
    )
    seq_hash: UUID = Field(
        default=NULL_ID,
        description="The first 128 bits of the SHA256 hash of the sorted contig seq hashes concatenated together. If the sequence has no contigs, the null UUID is returned.",
    )
    uri: str | None = Field(
        default=None, description="The URI of the sequence data, if available."
    )
    file_id: UUID | None = Field(
        default=None,
        description="The unique file identifier for the sequence data. FOREIGN KEY",
    )
    file: File | None = Field(
        default=None, description="The file representing the sequence data."
    )
    file_format: enum.SeqFileFormat | None = Field(
        default=None, description="The format of the sequence file."
    )
    file_compression: enum.FileCompression | None = Field(
        default=None, description="The compression of the sequence file."
    )
    file_hash: UUID | None = Field(
        default=None,
        description="The first 128 bits of the SHA256 hash of the uncompressed sequence file representation.",
    )
    read_set_id: UUID | None = Field(
        default=None,
        description="The unique identifier for the single read set used to generate the assembly, if available. FOREIGN KEY",
    )
    read_set: ReadSet | None = Field(default=None, description="The read set.")
    read_set2_id: UUID | None = Field(
        default=None,
        description="The unique identifier for a potential second read set used to generate the assembly. FOREIGN KEY",
    )
    read_set2: ReadSet | None = Field(default=None, description="The second read set.")
    protocol_id: UUID | None = Field(
        default=None,
        description="The unique identifier for the protocol used to generate the sequence from reads, if available. FOREIGN KEY",
    )
    protocol: Protocol | None = Field(default=None, description="The protocol.")
    contigs: list[Contig] = Field(
        default_factory=list,
        description="The contigs that make up the sequence. No duplicate contigs are allowed. If zero contigs are provided, the sequence is considered to be not available yet.",
    )

    def get_ref_seq_ids(self) -> set[UUID]:
        """Return the distinct reference identifiers declared by the contigs."""
        return {
            ref_seq_id
            for contig in self.contigs
            if (ref_seq_id := contig.get_ref_seq_id()) is not None
        }

    @computed_field(  # type: ignore[prop-decorator]
        description="Whether the sequence has its contigs processed and available."
    )
    @property
    def is_available(self) -> bool:
        """Return whether the sequence has at least one processed contig."""
        return len(self.contigs) > 0

    @computed_field(  # type: ignore[prop-decorator]
        description="The number of contigs in the sequence. Zero if not available."
    )
    @cached_property
    def n_contigs(self) -> int:
        """Return the number of contigs in this sequence."""
        return len(self.contigs)

    @computed_field(  # type: ignore[prop-decorator]
        description="The total length of all contigs in the sequence. Zero if not available."
    )
    @cached_property
    def length(self) -> int:
        """Return the total contig length, or zero when no contigs are available."""
        return sum(contig.length for contig in self.contigs) if self.contigs else 0

    @computed_field(  # type: ignore[prop-decorator]
        description="The length of the longest contig in the sequence. Zero if not available."
    )
    @cached_property
    # TODO: consider making this a computed field, add similar fields
    def max_contig_length(self) -> int:
        """Return the longest contig length, or zero when no contigs are available."""
        return max(contig.length for contig in self.contigs) if self.contigs else 0

    @computed_field(  # type: ignore[prop-decorator]
        description="The length of the shortest contig in the sequence. Zero if not available."
    )
    @cached_property
    def min_contig_length(self) -> int:
        """Return the shortest contig length, or zero when no contigs are available."""
        return min(contig.length for contig in self.contigs) if self.contigs else 0

    @computed_field(  # type: ignore[prop-decorator]
        description="The median length of the contigs in the sequence. Zero if not available."
    )
    @cached_property
    def median_contig_length(self) -> float:
        """Return the median contig length, or zero when no contigs are available."""
        if not self.contigs:
            return 0.0
        lengths = sorted(contig.length for contig in self.contigs)
        n = len(lengths)
        if n % 2 == 0:
            return (lengths[n // 2 - 1] + lengths[n // 2]) / 2
        else:
            return float(lengths[n // 2])

    @computed_field(  # type: ignore[prop-decorator]
        description="The N50 of the sequence assembly. N50 is the length of the shortest contig such that the sum of contigs of this length or longer is at least 50% of the total assembly length. Zero if not available."
    )
    @cached_property
    def n50(self) -> int:
        """Return the assembly N50 contig length.

        Returns:
            The shortest contig length covering at least half the assembly, or zero.

        Raises:
            RuntimeError: If the N50 accumulation unexpectedly cannot find a breakpoint.
        """
        if not self.contigs:
            return 0
        # Sort contigs by length in descending order
        sorted_lengths = sorted(
            (contig.length for contig in self.contigs), reverse=True
        )
        # Calculate 50% of total assembly length
        half_total = self.length / 2
        # Find the breakpoint where cumulative sum reaches 50%
        cumulative_sum = 0
        for length in sorted_lengths:
            cumulative_sum += length
            if cumulative_sum >= half_total:
                return length
        raise RuntimeError("Unreachable code reached in n50 calculation")

    @field_validator("file_format", mode="before")
    @classmethod
    def _validate_file_format(
        cls, value: enum.SeqFileFormat | str | int | None
    ) -> enum.SeqFileFormat | None:
        """Normalize the sequence-file format from its accepted enum representation."""
        return validate_int_enum_value_or_none(enum.SeqFileFormat, value)  # type: ignore[return-value]

    @field_validator("file_compression", mode="before")
    @classmethod
    def _validate_file_compression(
        cls, value: enum.FileCompression | str | int | None
    ) -> enum.FileCompression | None:
        """Normalize sequence-file compression from its accepted enum representation."""
        return validate_int_enum_value_or_none(enum.FileCompression, value)  # type: ignore[return-value]

    @field_validator("contigs", mode="before")
    @classmethod
    def _validate_contigs(
        cls, value: list[Contig | dict[str, Any]] | str
    ) -> list[Contig]:
        """Normalize JSON contigs and reject duplicate contig identifiers."""
        contigs: list[Contig]
        if isinstance(value, str):
            # Convert json list of dict objects to Contig model instances
            contigs = [Contig.model_validate(x) for x in json.loads(value)]
        elif isinstance(value, list):
            contigs = [
                Contig.model_validate(x) if isinstance(x, dict) else x for x in value
            ]
        else:
            raise ValueError("Contigs must be a list or a JSON-encoded list")
        # Check for duplicate contig sequences
        seen_hashes = set()
        for contig in contigs:
            if contig.id in seen_hashes:
                raise ValueError(f"Duplicate contig with hash/id {contig.id} found")
            seen_hashes.add(contig.id)
        return contigs

    @model_validator(mode="after")
    def _validate_state(self) -> Self:
        """Validate sequence links and derive a hash from available contigs."""
        if self.file_id is not None:
            if self.file_format is None:
                raise ValueError("file_format must be provided when linking a file")
            if self.file_compression is None:
                self.file_compression = enum.FileCompression.NONE
        if self.uri is not None and self.file_id is not None:
            raise ValueError("Cannot have both uri and file_id")
        if self.read_set_id is None:
            if self.read_set2_id is not None:
                raise ValueError(
                    "Cannot have read_set2_id if read_set_id is not provided"
                )
        elif self.read_set2_id == self.read_set_id:
            raise ValueError("read_set2_id must be different from read_set_id")
        if self.seq_hash == NULL_ID and self.contigs:
            contig_hashes_bytes = sorted(x.id.bytes for x in self.contigs)
            concatenated = b"".join(contig_hashes_bytes)
            self.seq_hash = UUID(hashlib.sha256(concatenated).digest()[:16].hex())
        return self

    @field_serializer("contigs")
    def _serialize_contigs(self, value: list[Contig]) -> str:
        """Serialize contigs as a JSON list of model representations."""
        return json.dumps([contig.model_dump() for contig in value])

    @staticmethod
    def get_nucleotide_seq_from_nextclade_format(
        ref_seq: str, nextclade_dict: dict[str, Any]
    ) -> str:
        """Reconstruct a nucleotide sequence from a NextClade representation.

        Args:
            ref_seq: Reference sequence used by the NextClade result.
            nextclade_dict: NextClade substitutions, ranges, insertions, and alignment.

        Returns:
            The reconstructed lower-case nucleotide sequence.

        Raises:
            ValueError: If a substitution's reference nucleotide differs from ``ref_seq``.
        """
        seq = list(ref_seq)
        _apply_nextclade_substitutions(seq, nextclade_dict.get("substitutions"))
        _apply_nextclade_non_acgtn_ranges(seq, nextclade_dict.get("non_acgtns"))
        _apply_nextclade_position_ranges(seq, nextclade_dict.get("missings"), "n")
        _apply_nextclade_position_ranges(seq, nextclade_dict.get("deletions"), "")
        _apply_nextclade_insertions(seq, nextclade_dict.get("insertions"))
        _apply_nextclade_alignment_bounds(
            seq,
            nextclade_dict.get("alignment_start"),
            nextclade_dict.get("alignment_end"),
        )
        return "".join(seq)


def _apply_nextclade_substitutions(seq: list[str], substitutions: str | None) -> None:
    """Apply substitutions after validating their reference nucleotides."""
    if not substitutions:
        return
    for substitution in substitutions.split(","):
        reference_nucleotide = substitution[0].lower()
        position = int(substitution[1:-1])
        mutated_nucleotide = substitution[-1].lower()
        if seq[position - 1] != reference_nucleotide:
            raise ValueError(
                f"Provided reference sequence does not match with reference positions encoded in substitutions at position {position:d}: {seq[position - 1].upper():s} provided, found {reference_nucleotide.upper():s}"
            )
        seq[position - 1] = mutated_nucleotide.lower()


def _apply_nextclade_non_acgtn_ranges(
    seq: list[str], non_acgtn_ranges: str | None
) -> None:
    """Apply ranges containing symbols outside the A/C/G/T/N alphabet."""
    if not non_acgtn_ranges:
        return
    for range_text in non_acgtn_ranges.split(","):
        symbol = range_text[0].lower()
        range_bounds = range_text[2:].split("-")
        range_start = int(range_bounds[0])
        range_end = int(range_bounds[1]) if len(range_bounds) == 2 else range_start
        for position in range(range_start, range_end + 1):
            seq[position - 1] = symbol


def _apply_nextclade_position_ranges(
    seq: list[str], ranges: str | None, replacement: str
) -> None:
    """Replace each single position or inclusive position range."""
    if not ranges:
        return
    for range_text in ranges.split(","):
        range_bounds = range_text.split("-")
        range_start = int(range_bounds[0])
        range_end = int(range_bounds[1]) if len(range_bounds) == 2 else range_start
        for position in range(range_start, range_end + 1):
            seq[position - 1] = replacement


def _apply_nextclade_insertions(seq: list[str], insertions: str | None) -> None:
    """Append inserted symbols after each encoded reference position."""
    if not insertions:
        return
    for insertion in insertions.split(","):
        insertion_parts = insertion.split(":")
        position = int(insertion_parts[0])
        inserted_symbols = insertion_parts[1]
        seq[position - 1] += inserted_symbols.lower()


def _apply_nextclade_alignment_bounds(
    seq: list[str], alignment_start: int | str | None, alignment_end: int | str | None
) -> None:
    """Blank reference positions outside the reported inclusive alignment."""
    if alignment_start:
        for position in range(1, int(alignment_start)):
            seq[position - 1] = ""
    if alignment_end:
        for position in range(int(alignment_end) + 1, len(seq) + 1):
            seq[position - 1] = ""


class SeqIdentifier(BaseIdentifier):
    """Represents an external identifier associated with a sequence."""

    ENTITY: ClassVar = BaseIdentifier.create_entity(
        Seq,
        relationship_field_name="seq",
        snake_case_plural_name="seq_identifiers",
        table_name="seq_identifier",
    )
    NAME: ClassVar = "SeqIdentifier"
    MODEL_CLASS: ClassVar = Seq

    seq: Seq | None = Field(
        default=None, description="The sequence associated with this identifier."
    )


class HasSeqMixin:
    """Encapsulates optional sequence relationship fields for derived result models."""

    # Annotation-only: an assigned Field lingers as class attr -> pydantic shadow warning
    seq_id: Annotated[
        UUID | None,
        Field(
            default=None,
            description="The unique identifier for the sequence from which these results were obtained. FOREIGN KEY",
        ),
    ]
    seq: Annotated[Seq | None, Field(default=None, description="The sequence.")]
