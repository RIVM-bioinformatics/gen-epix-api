"""Define the common interface for sequence codecs."""

from abc import ABC, abstractmethod
from uuid import UUID

from gen_epix.util.seq_codec.seq_info import SeqInfo


class BaseSeqCodec(ABC):
    """Encapsulate encoding, decoding and inspection of sequence frames."""

    @classmethod
    @abstractmethod
    def encode(
        cls, sequences: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        """Encode sequences into independent frames."""

    @classmethod
    @abstractmethod
    def decode(
        cls,
        sequences: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode and validate independent frames."""

    @classmethod
    @abstractmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Inspect frame metadata without validating its decoded content."""

    @classmethod
    def get_ref_seq_id(cls, encoded_seq: bytes) -> UUID | None:
        """Return the unverified reference identity declared by a frame."""
        return cls.get_seq_info(encoded_seq).ref_seq_id
