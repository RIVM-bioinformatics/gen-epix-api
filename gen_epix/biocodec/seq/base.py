"""Define the common interface for sequence codecs."""

from abc import ABC, abstractmethod
from uuid import UUID

from gen_epix.biocodec.seq.capability import SeqCodecCapability
from gen_epix.biocodec.seq.enum import (
    SEQ_TYPE_SYMBOLS_MAP,
    ReferenceMode,
    SeqType,
)
from gen_epix.biocodec.seq.seq_info import SeqInfo


class SeqCodec(ABC):
    """Encapsulate encoding, decoding and inspection of sequence frames."""

    @staticmethod
    def validate_encode_args(
        capabilities: SeqCodecCapability,
        sequences: list[str],
        ref_seq: str | None,
        filter_gaps: bool,
        seq_type: SeqType,
    ) -> tuple[list[tuple[bytes, SeqType]], bytes | None]:
        """Validate a batch against codec capabilities and canonicalize it.

        Args:
            capabilities: Supported types and reference policy.
            sequences: Sequences in their requested output order.
            ref_seq: Optional reference; an empty string is a supplied reference.
            filter_gaps: Whether to remove target gaps before validation.
            seq_type: Explicit target alphabet or automatic selection.

        Returns:
            Canonical target bytes with their resolved types and the reference.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If an argument or combination is not supported.
        """
        if not isinstance(sequences, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if not isinstance(seq_type, SeqType):
            raise TypeError("seq_type must be a SeqType")
        if seq_type != SeqType.AUTO_DETECT and seq_type not in capabilities.seq_types:
            raise ValueError("Sequence type is not supported by this codec")
        if filter_gaps and not capabilities.supports_filter_gaps:
            raise ValueError("Filtering gaps is not supported by this codec")
        if len(sequences) > 1 and not capabilities.supports_batch:
            raise ValueError("Batch encoding is not supported by this codec")
        reference = SeqCodec._prepare_reference(capabilities, ref_seq)
        targets = [
            SeqCodec._prepare_target(
                capabilities, sequence, index, filter_gaps, seq_type
            )
            for index, sequence in enumerate(sequences)
        ]
        return targets, reference

    @staticmethod
    def _prepare_reference(
        capabilities: SeqCodecCapability, ref_seq: str | None
    ) -> bytes | None:
        """Validate and normalize a reference against its codec policy."""
        if ref_seq is not None and not isinstance(ref_seq, str):
            raise TypeError("Reference must be a string or None")
        if ref_seq is None and capabilities.reference_mode == ReferenceMode.REQUIRED:
            raise ValueError("A reference sequence is required")
        if (
            ref_seq is not None
            and capabilities.reference_mode == ReferenceMode.FORBIDDEN
        ):
            raise ValueError("This codec does not accept a reference sequence")

        if ref_seq is None:
            return None
        try:
            reference = ref_seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Reference must contain ASCII symbols") from error
        reference_symbols = set(reference.decode("ascii"))
        if not any(
            reference_symbols <= SEQ_TYPE_SYMBOLS_MAP[allowed]
            for allowed in capabilities.reference_types
        ):
            raise ValueError("Reference contains unsupported symbols")
        return reference

    @staticmethod
    def _prepare_target(
        capabilities: SeqCodecCapability,
        sequence: str,
        index: int,
        filter_gaps: bool,
        seq_type: SeqType,
    ) -> tuple[bytes, SeqType]:
        """Canonicalize one target and determine its permitted alphabet."""
        if not isinstance(sequence, str):
            raise TypeError(f"Sequence {index} must be a string")
        try:
            canonical = sequence.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError(f"Sequence {index} must contain ASCII symbols") from error
        if filter_gaps:
            canonical = canonical.replace(b"-", b"")
        symbols = set(canonical.decode("ascii"))
        if seq_type == SeqType.AUTO_DETECT:
            candidates = [
                candidate
                for candidate, allowed in SEQ_TYPE_SYMBOLS_MAP.items()
                if symbols <= allowed
            ]
            if not candidates:
                raise ValueError(f"Sequence {index} has no supported alphabet")
            seq_type = min(
                candidates,
                key=lambda candidate: (
                    len(SEQ_TYPE_SYMBOLS_MAP[candidate]),
                    candidate.value,
                ),
            )
        elif not symbols <= SEQ_TYPE_SYMBOLS_MAP[seq_type]:
            raise ValueError(f"Sequence {index} contains invalid symbols")
        if seq_type not in capabilities.seq_types:
            raise ValueError(f"Sequence {index} has an unsupported alphabet")
        return canonical, seq_type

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

    @staticmethod
    @abstractmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect frame metadata, optionally decoding to obtain missing values."""

    @classmethod
    @abstractmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Inspect frame metadata without validating its decoded content."""

    @classmethod
    def get_ref_seq_id(cls, encoded_seq: bytes) -> UUID | None:
        """Return the unverified reference identity declared by a frame."""
        return cls.get_seq_info(encoded_seq).ref_seq_id
