"""Define SeqInfo metadata declared by encoded biological sequences."""

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from gen_epix.biocodec.seq.enum import Alphabet, CodecParameter, SeqCodecId


@dataclass(frozen=True)
class SeqInfo:  # pylint: disable=too-many-instance-attributes
    """Represent sequence metadata, which may be unknown or unverified.

    Attributes:
        codec_id: Codec that produced the frame.
        codec_version: Frame format version, not the library version.
        encoded_size: Frame size in bytes.
        decoded_size: Canonical sequence length in ASCII bytes.
        shape: Sequence dimensions, including retained gaps and stops.
        is_lossless: Whether canonical input is recoverable exactly.
        alphabet: Declared sequence alphabet, if recorded.
        seq_hash: First 16 bytes of the canonical sequence's SHA-256 digest.
        checksum: Format-specific frame integrity value.
        dependencies: Required dependency identities, or an empty tuple if none.
        block_count: Number of logical access units in the frame.
        has_index: Whether the frame contains a random-access index.
        parameters: Recorded codec parameter identifiers and values.
        ref_based: Whether the frame uses a reference sequence.
        ref_seq_hash: First 16 bytes of the canonical reference's SHA-256 digest.
    """

    codec_id: SeqCodecId | None = None
    codec_version: int | None = None
    encoded_size: int | None = None
    decoded_size: int | None = None
    shape: tuple[int] | None = None
    is_lossless: bool | None = None
    alphabet: Alphabet | None = None
    seq_hash: bytes | None = None
    checksum: bytes | None = None
    dependencies: tuple[bytes, ...] | None = None
    block_count: int | None = None
    has_index: bool | None = None
    parameters: tuple[tuple[CodecParameter, int | Enum | bool], ...] | None = None
    ref_based: bool | None = None
    ref_seq_hash: bytes | None = None

    @property
    def length(self) -> int | None:
        """Return the declared decoded length, when known."""
        return self.decoded_size

    @property
    def seq_id(self) -> UUID | None:
        """Return the sequence identity as a UUID, when known."""
        return UUID(bytes=self.seq_hash) if self.seq_hash is not None else None

    @property
    def ref_seq_id(self) -> UUID | None:
        """Return the reference identity as a UUID, when known."""
        return UUID(bytes=self.ref_seq_hash) if self.ref_seq_hash is not None else None
