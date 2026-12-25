"""Define the common interface for sequence codecs."""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator
from inspect import isabstract
from typing import ClassVar, Final
from uuid import UUID

from gen_epix.biocodec.exception import UnsupportedOperationError
from gen_epix.biocodec.seq.enum import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    CodecId,
    RefSeqMode,
)
from gen_epix.biocodec.seq.seq_coded_capability import SeqCodecCapability
from gen_epix.biocodec.seq.seq_info import SeqInfo


class SeqCodec(ABC):
    """Encapsulate encoding, decoding and inspection of sequence frames."""

    NULL_CODEC_ID: Final = None
    CAPABILITIES: ClassVar[SeqCodecCapability]

    @property
    def _CODEC_ID(self) -> CodecId | None:  # pylint: disable=invalid-name
        """Return the unset codec identifier on the abstract base."""
        return self.NULL_CODEC_ID

    @staticmethod
    def validate_encode_args(
        capabilities: SeqCodecCapability,
        seqs: list[str],
        ref_seq: str | None,
        filter_gaps: bool,
        alphabet: Alphabet,
    ) -> tuple[list[tuple[bytes, Alphabet]], bytes | None]:
        """Validate a batch against codec capabilities and canonicalize it.

        Args:
            capabilities: Supported types and reference policy.
            seqs: Sequences in their requested output order.
            ref_seq: Optional reference; an empty string is a supplied reference sequence.
            filter_gaps: Whether to remove target gaps before validation.
            alphabet: Explicit target alphabet or automatic selection.

        Returns:
            Canonical target bytes with their resolved types and the reference.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If an argument or combination is not supported.
        """
        if not isinstance(seqs, list):
            raise TypeError("seqs must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if not isinstance(alphabet, Alphabet):
            raise TypeError("alphabet must be a Alphabet")
        if alphabet != Alphabet.AUTO_DETECT and alphabet not in capabilities.alphabets:
            raise ValueError("Sequence type is not supported by this codec")
        if filter_gaps and not capabilities.supports_filter_gaps:
            raise ValueError("Filtering gaps is not supported by this codec")
        if len(seqs) > 1 and not capabilities.supports_batch:
            raise ValueError("Batch encoding is not supported by this codec")
        reference = SeqCodec._prepare_reference(capabilities, ref_seq)
        targets = [
            SeqCodec._prepare_target(
                capabilities, sequence, index, filter_gaps, alphabet
            )
            for index, sequence in enumerate(seqs)
        ]
        return targets, reference

    @staticmethod
    def _prepare_reference(
        capabilities: SeqCodecCapability, ref_seq: str | None
    ) -> bytes | None:
        """Validate and normalize a reference against its codec policy."""
        if ref_seq is not None and not isinstance(ref_seq, str):
            raise TypeError("Reference must be a string or None")
        if ref_seq is None and capabilities.ref_seq_mode == RefSeqMode.REQUIRED:
            raise ValueError("A reference sequence is required")
        if ref_seq is not None and capabilities.ref_seq_mode == RefSeqMode.FORBIDDEN:
            raise ValueError("This codec does not accept a reference sequence")

        if ref_seq is None:
            return None
        try:
            reference = ref_seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Reference must contain ASCII symbols") from error
        reference_symbols = set(reference.decode("ascii"))
        if not any(
            reference_symbols <= ALPHABET_SYMBOLS_MAP[allowed]
            for allowed in capabilities.alphabets
        ):
            raise ValueError("Reference contains unsupported symbols")
        return reference

    @staticmethod
    def _prepare_target(
        capabilities: SeqCodecCapability,
        sequence: str,
        index: int,
        filter_gaps: bool,
        alphabet: Alphabet,
    ) -> tuple[bytes, Alphabet]:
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
        if alphabet == Alphabet.AUTO_DETECT:
            candidates = [
                candidate
                for candidate, allowed in ALPHABET_SYMBOLS_MAP.items()
                if symbols <= allowed
            ]
            if not candidates:
                raise ValueError(f"Sequence {index} has no supported alphabet")
            alphabet = min(
                candidates,
                key=lambda candidate: (
                    len(ALPHABET_SYMBOLS_MAP[candidate]),
                    candidate.value,
                ),
            )
        elif not symbols <= ALPHABET_SYMBOLS_MAP[alphabet]:
            raise ValueError(f"Sequence {index} contains invalid symbols")
        if alphabet not in capabilities.alphabets:
            raise ValueError(f"Sequence {index} has an unsupported alphabet")
        return canonical, alphabet

    @classmethod
    @abstractmethod
    def _encode_many(
        cls, seqs: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        """Encode sequences into independent frames."""

    @classmethod
    @abstractmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode and validate independent frames."""

    @staticmethod
    def _validate_batch_container(seqs: object, message: str) -> None:
        if isinstance(seqs, (str, bytes)):
            raise TypeError(message)

    @classmethod
    def encode(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> bytes:
        """Encode one sequence as an independent frame."""
        return cls._encode_many([seq], ref_seq, filter_gaps)[0]

    @classmethod
    def encode_many(
        cls,
        seqs: Iterable[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> list[bytes]:
        """Encode an iterable of sequences, returning frames in input order.

        A failing batch returns no frames. The iterable is consumed once and
        materialized before compression.

        Args:
            seqs: Input sequences, not a single string.
            ref_seq: Optional reference shared by the batch.
            filter_gaps: Whether to discard target gap symbols.

        Returns:
            One independent frame per sequence.

        Raises:
            TypeError: If the input or an element has an invalid type.
            ValueError: If a sequence or codec argument is invalid.
        """
        cls._validate_batch_container(
            seqs, "seqs must be an iterable of strings, not a string"
        )
        return cls._encode_many(list(seqs), ref_seq, filter_gaps)

    @classmethod
    def decode(
        cls,
        encoded_seq: bytes,
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> str:
        """Decode and validate one frame."""
        return cls._decode_many([encoded_seq], ref_seq, max_decoded_length)[0]

    @classmethod
    def decode_many(
        cls,
        seqs: Iterable[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode an iterable of frames, returning sequences in input order.

        A failing batch returns no sequences. The iterable is consumed once.

        Args:
            seqs: Input frames, not a single byte string.
            ref_seq: Optional reference shared by the batch.
            max_decoded_length: Maximum decoded length per frame, or None.

        Returns:
            One canonical sequence per frame.

        Raises:
            TypeError: If the input or an element has an invalid type.
            ValueError: If a frame, reference or length limit is invalid.
        """
        cls._validate_batch_container(
            seqs, "seqs must be an iterable of frames, not bytes"
        )
        return cls._decode_many(list(seqs), ref_seq, max_decoded_length)

    @classmethod
    def encode_stream(
        cls,
        seqs: Iterable[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> Iterator[bytes]:
        """Yield one encoded frame at a time without materializing the input.

        Errors are raised during iteration; frames yielded earlier remain valid.
        The shared options are checked even when the input is empty.

        Arguments:
            seqs: Input sequences, not a single string.
            ref_seq: Optional reference shared by the batch.
            filter_gaps: Whether to remove gaps from the sequences before encoding.

        Yields:
            One independent frame per sequence.

        Raises:
            TypeError: If the input or an element has an invalid type.
            ValueError: If a sequence or codec argument is invalid.
        """
        cls._validate_batch_container(
            seqs, "seqs must be an iterable of strings, not a string"
        )
        cls._encode_many([], ref_seq, filter_gaps)
        for seq in seqs:
            yield cls.encode(seq, ref_seq, filter_gaps)

    @classmethod
    def decode_stream(
        cls,
        seqs: Iterable[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> Iterator[str]:
        """Yield decoded sequences one at a time; errors arise during iteration.

        Arguments:
            seqs: Input frames, not a single byte string.
            ref_seq: Optional reference shared by the batch.
            max_decoded_length: Maximum decoded length for each sequence.

        Yields:
            One canonical sequence per frame.

        Raises:
            TypeError: If the input or an element has an invalid type.
            ValueError: If a frame, reference or length limit is invalid.
        """
        cls._validate_batch_container(
            seqs, "seqs must be an iterable of frames, not bytes"
        )
        cls._decode_many([], ref_seq, max_decoded_length)
        for seq in seqs:
            yield cls.decode(seq, ref_seq, max_decoded_length)

    @classmethod
    def validate(
        cls,
        encoded_seq: bytes,
        *,
        full: bool = True,
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> None:
        """Validate frame metadata or fully decode and verify its content.

        Args:
            encoded_seq: One complete encoded frame.
            full: If true, reconstruct and verify the content and reference.
                Otherwise, check available framing metadata only.
            ref_seq: Reference required by reference-dependent frames.
            max_decoded_length: Maximum decoded length; structural checks require
                a declared decoded length.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If the frame, reference or length limit is invalid.
        """
        if not isinstance(full, bool):
            raise TypeError("full must be a boolean")
        if full:
            cls.decode(encoded_seq, ref_seq, max_decoded_length)
        else:
            info = cls.get_info(encoded_seq)
            if max_decoded_length is not None:
                if (
                    not isinstance(max_decoded_length, int)
                    or isinstance(max_decoded_length, bool)
                    or max_decoded_length < 0
                ):
                    raise ValueError(
                        "Maximum decoded length must be a non-negative integer"
                    )
                if info.decoded_size is None:
                    raise ValueError("Decoded length is unavailable without decoding")
                if info.decoded_size > max_decoded_length:
                    raise ValueError("Decoded length exceeds limit")

    @classmethod
    def get_capabilities(cls) -> SeqCodecCapability:
        """Return the immutable capability description of the codec."""
        return cls.CAPABILITIES

    @classmethod
    def get_dependencies(cls, encoded_seq: bytes) -> tuple[bytes, ...] | None:
        """Return declared dependency identities, if known."""
        return cls.get_info(encoded_seq).dependencies

    @classmethod
    def decode_region(
        cls,
        encoded_seq: bytes,
        start: int,
        end: int,
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> str:
        """Decode a zero-based, half-open region after validating the whole frame.

        This fallback reconstructs the complete sequence and is not indexed
        access. The length limit applies to the complete decoded sequence.

        Args:
            encoded_seq: A complete sequence frame.
            start: Inclusive zero-based start.
            end: Exclusive zero-based end.
            ref_seq: Reference required to decode the frame.
            max_decoded_length: Maximum permitted length of the full sequence.

        Returns:
            The requested region, including an empty string for an empty range.

        Raises:
            ValueError: If the range is invalid or outside the sequence, or if
                decoding fails.
        """
        if not all(
            isinstance(value, int) and not isinstance(value, bool)
            for value in (start, end)
        ):
            raise ValueError("Region must be a non-negative, ordered integer range")
        if start < 0 or end < start:
            raise ValueError("Region must be a non-negative, ordered integer range")
        sequence = cls.decode(encoded_seq, ref_seq, max_decoded_length)
        if end > len(sequence):
            raise ValueError("Region exceeds decoded sequence length")
        return sequence[start:end]

    @staticmethod
    def build_index(encoded_seq: bytes, ref_seq: str | None = None) -> object:
        """Raise when indexed access is unavailable for a frame.

        Args:
            encoded_seq: A complete sequence frame.
            ref_seq: Reference required by a reference-based frame.

        Raises:
            UnsupportedOperationError: This codec does not provide an index.
        """
        raise UnsupportedOperationError("This codec does not support indexed access")

    @classmethod
    @abstractmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Estimate frame bytes cheaply without actually encoding the sequence.

        The estimate is approximate, not a bound on the resulting frame size.
        """

    @staticmethod
    def _validate_target_codec(target_codec: type["SeqCodec"]) -> None:
        if (
            not isinstance(target_codec, type)
            or not issubclass(target_codec, SeqCodec)
            or isabstract(target_codec)
        ):
            raise TypeError("Target codec must be a concrete SeqCodec class")

    @classmethod
    def transcode(  # pylint: disable=too-many-arguments
        cls,
        encoded_seq: bytes,
        target_codec: type["SeqCodec"],
        *,
        ref_seq: str | None = None,
        target_ref_seq: str | None = None,
        filter_gaps: bool = False,
        max_decoded_length: int | None = None,
    ) -> bytes:
        """Decode one frame and encode it with the target codec and reference.

        Args:
            encoded_seq: Complete frame to decode.
            target_codec: Concrete codec class used to encode the result.
            ref_seq: Source frame reference, when required.
            target_ref_seq: Target encoding reference, when required.
            filter_gaps: Remove target gaps during encoding.
            max_decoded_length: Maximum decoded source length, or None.

        Returns:
            A complete target frame.

        Raises:
            TypeError: If the target codec or another argument has an invalid type.
            ValueError: If decoding or target encoding fails.
        """
        cls._validate_target_codec(target_codec)
        sequence = cls.decode(encoded_seq, ref_seq, max_decoded_length)
        return target_codec.encode(sequence, target_ref_seq, filter_gaps)

    @classmethod
    def transcode_many(  # pylint: disable=too-many-arguments
        cls,
        encoded_seqs: Iterable[bytes],
        target_codec: type["SeqCodec"],
        *,
        ref_seq: str | None = None,
        target_ref_seq: str | None = None,
        filter_gaps: bool = False,
        max_decoded_length: int | None = None,
    ) -> list[bytes]:
        """Transcode a batch, returning frames only if the entire batch succeeds.

        The source and target references are shared across the batch. The input
        is consumed once and materialized before target encoding.

        Args:
            encoded_seqs: Iterable of complete frames.
            target_codec: Concrete codec class used for the results.
            ref_seq: Source frame reference, when required.
            target_ref_seq: Target encoding reference, when required.
            filter_gaps: Remove target gaps during encoding.
            max_decoded_length: Maximum decoded length per source frame, or None.

        Returns:
            One target frame per input frame, in order.

        Raises:
            TypeError: If the input, codec, or another argument has an invalid type.
            ValueError: If any frame or codec argument is invalid.
        """
        cls._validate_target_codec(target_codec)
        seqs = cls.decode_many(encoded_seqs, ref_seq, max_decoded_length)
        return target_codec.encode_many(seqs, target_ref_seq, filter_gaps)

    @classmethod
    def transcode_stream(  # pylint: disable=too-many-arguments
        cls,
        encoded_seqs: Iterable[bytes],
        target_codec: type["SeqCodec"],
        *,
        ref_seq: str | None = None,
        target_ref_seq: str | None = None,
        filter_gaps: bool = False,
        max_decoded_length: int | None = None,
    ) -> Iterator[bytes]:
        """Lazily transcode independent frames; errors arise during iteration.

        Previously yielded frames remain delivered if a later frame fails.
        Shared options are validated even if the input is empty.

        Args:
            encoded_seqs: Iterable of complete frames.
            target_codec: Concrete codec class used for the results.
            ref_seq: Source frame reference, when required.
            target_ref_seq: Target encoding reference, when required.
            filter_gaps: Remove target gaps during encoding.
            max_decoded_length: Maximum decoded length per source frame, or None.

        Yields:
            One target frame per input frame, in order.

        Raises:
            TypeError: If the input, codec, or another argument has an invalid type.
            ValueError: If any frame or codec argument is invalid.
        """
        cls._validate_target_codec(target_codec)
        cls._validate_batch_container(
            encoded_seqs, "encoded_seqs must be an iterable of frames, not bytes"
        )
        cls._decode_many([], ref_seq, max_decoded_length)
        target_codec.encode_many([], target_ref_seq, filter_gaps)
        for encoded_seq in encoded_seqs:
            yield cls.transcode(
                encoded_seq,
                target_codec,
                ref_seq=ref_seq,
                target_ref_seq=target_ref_seq,
                filter_gaps=filter_gaps,
                max_decoded_length=max_decoded_length,
            )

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
