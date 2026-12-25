"""Define metadata declared by encoded biological sequences."""

from dataclasses import dataclass
from enum import Enum
from uuid import UUID

from gen_epix.biocodec.seq.enum import CodecId, CodecParameter, SeqType


@dataclass(frozen=True)
class SeqInfo:
    """Represent sequence metadata, which may be unknown or unverified."""

    codec_id: CodecId | None = None
    codec_version: int | None = None
    data_type: SeqType | None = None
    encoded_size: int | None = None
    decoded_size: int | None = None
    shape: tuple[int] | None = None
    is_lossless: bool | None = None
    content_hash: bytes | None = None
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
    def seq_hash(self) -> UUID | None:
        """Return the sequence identity as a UUID, when known."""
        return UUID(bytes=self.content_hash) if self.content_hash is not None else None

    @property
    def ref_seq_id(self) -> UUID | None:
        """Return the reference identity as a UUID, when known."""
        return UUID(bytes=self.ref_seq_hash) if self.ref_seq_hash is not None else None
