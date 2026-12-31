"""Define SeqCodec, the shared sequence-frame interface and validation helpers."""

import base64
import binascii
from abc import ABC, abstractmethod
from collections.abc import Callable, Generator, Iterable, Iterator
from contextlib import ExitStack, closing, nullcontext
from gzip import open as gzip_open
from hashlib import sha256
from inspect import isabstract
from io import TextIOWrapper
from pathlib import Path
from typing import BinaryIO, ClassVar, TextIO, cast
from uuid import UUID

from gen_epix.biocodec.exception import UnsupportedOperationError
from gen_epix.biocodec.seq.enum import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    RefSeqMode,
    SeqCodecId,
)
from gen_epix.biocodec.seq.seq_codec_spec import SeqCodecSpec
from gen_epix.biocodec.seq.seq_info import SeqInfo

FastaSource = str | Path | TextIO | BinaryIO
FastaOutput = str | Path | TextIO
PAYLOAD_ENCODINGS = ("base64", "hex")


class SeqCodec(ABC):  # pylint: disable=too-many-public-methods
    """Encapsulates encoding, decoding and inspection of sequence frames.

    Subclasses declare their own identifier and immutable spec.
    Batch methods return results in input order; streaming methods yield
    incrementally and can raise after yielding earlier results. Frame metadata
    is not necessarily authenticated or validated against decoded content.

    Attributes:
        CODEC_ID: Identifier of the codec.
        SPEC: Supported encoding and decoding features.
    """

    CODEC_ID: ClassVar[SeqCodecId]
    SPEC: ClassVar[SeqCodecSpec]

    @staticmethod
    def _decode_fasta_payload(payload: str, payload_encoding: str) -> bytes:
        """Decode one unwrapped FASTA payload without ignoring invalid characters.

        Raises:
            ValueError: If the encoding or payload is invalid.
        """
        if payload_encoding == "base64":
            return base64.b64decode(payload, validate=True)
        if payload_encoding == "hex":
            return binascii.unhexlify(payload)
        raise ValueError(f"Unknown payload encoding: {payload_encoding}")

    @classmethod
    def get_fasta_record_info(
        cls, payload: str, payload_encoding: str = "base64", *, decode: bool = False
    ) -> SeqInfo:
        """Inspect the text payload of one encoded FASTA record.

        Args:
            payload: Joined payload lines without the FASTA header.
            payload_encoding: Frame representation used by encode_fasta.
            decode: Request decoding-assisted metadata where supported.

        Returns:
            Frame metadata, which may be incomplete or unverified.

        Raises:
            ValueError: If the payload or frame is invalid.
        """
        return cls.get_info(
            cls._decode_fasta_payload(payload, payload_encoding), decode
        )

    @classmethod
    def _prepare_fasta(
        cls,
        source: FastaSource,
        output: FastaOutput,
        reference: FastaSource | None,
        encoding: str,
        payload_encoding: str,
    ) -> str | None:
        """Validate output and load the shared reference before writing.

        Raises:
            ValueError: If paths conflict, the payload encoding is unknown or
                the reference is invalid.
        """
        if payload_encoding not in PAYLOAD_ENCODINGS:
            raise ValueError(f"Unknown payload encoding: {payload_encoding}")
        if isinstance(output, (str, Path)):
            path = Path(output)
            for file in (source, reference):
                if isinstance(file, (str, Path)) and (
                    path.resolve() == Path(file).resolve()
                    or (path.exists() and path.samefile(file))
                ):
                    raise ValueError("Output must differ from input and reference")
        elif output is source or output is reference:
            raise ValueError("Output must differ from input and reference")

        return (
            cls.read_reference_fasta(reference, encoding)
            if reference is not None
            else None
        )

    @classmethod
    def _write_fasta(
        cls,
        source: FastaSource,
        output: FastaOutput,
        encoding: str,
        transform: Callable[[str], str],
    ) -> None:
        """Transform and write each contig before reading the next.

        Raises:
            ValueError: If a record cannot be converted.
        """
        with (
            closing(cls.read_fasta_records(source, encoding)) as records,
            (
                open(output, "w", encoding=encoding, newline="\n")
                if isinstance(output, (str, Path))
                else nullcontext(output)
            ) as stream,
        ):
            for number, (header, data) in enumerate(records, 1):
                try:
                    result = transform(data)
                    stream.write(f">{header}\n{result}\n")
                except ValueError as error:
                    raise ValueError(f"Record {number}: {error}") from error

    @classmethod
    def read_fasta(
        cls, file: str | Path | TextIO | BinaryIO, encoding: str = "ascii"
    ) -> Generator[str]:
        """Yield sequences from a FASTA file or stream.

        For paths, compression is detected from the file contents. Streams must
        provide either text or gzip-compressed bytes and are read from their
        current position. Sequence lines are joined without line terminators or
        other changes; headers are discarded. Files are opened on iteration and
        closed when the iterator is closed or exhausted. Caller-provided streams
        remain open. Encoding applies to files and binary streams, not already
        decoded text streams. Sequences are not checked against a codec alphabet.

        Args:
            file: Path, text stream, or gzip-compressed binary stream.
            encoding: Character encoding for files and binary streams.

        Yields:
            Each contig sequence in file order.

        Raises:
            ValueError: If sequence data occurs before the first FASTA header.
            OSError: If the file cannot be read or decompressed.
            LookupError: If the specified encoding is unknown.
            UnicodeDecodeError: If the data is invalid for the specified encoding.
        """
        with closing(cls.read_fasta_records(file, encoding)) as records:
            for _, sequence in records:
                yield sequence

    @staticmethod
    def read_fasta_records(
        file: FastaSource, encoding: str = "ascii"
    ) -> Generator[tuple[str, str]]:
        """Read FASTA records with the same stream ownership as read_fasta.

        Yields:
            Header without the leading marker and joined sequence lines.

        Raises:
            ValueError: If sequence data precedes the first header.
        """
        with ExitStack() as stack:
            text = SeqCodec._open_fasta_text(file, encoding, stack)
            header: str | None = None
            seq_lines: list[str] = []
            for line in text:
                line = line.rstrip("\r\n")
                if line.startswith(">"):
                    if header is not None:
                        yield header, "".join(seq_lines)
                    header = line[1:]
                    seq_lines = []
                elif line:
                    if header is None:
                        raise ValueError("FASTA sequence data precedes its header")
                    seq_lines.append(line)
            if header is not None:
                yield header, "".join(seq_lines)

    @staticmethod
    def _open_fasta_text(file: FastaSource, encoding: str, stack: ExitStack) -> TextIO:
        """Open or wrap a FASTA source as text, registering owned streams."""
        if isinstance(file, (str, Path)):
            # The local CLI intentionally supports operator-selected files.
            # ExitStack owns the stream through the parser's complete lifecycle.
            binary = stack.enter_context(open(file, "rb"))  # NOSONAR  # pylint: disable=consider-using-with
            text_stream = (
                gzip_open(binary, "rt", encoding=encoding)
                if binary.peek(2).startswith(b"\x1f\x8b")
                else TextIOWrapper(binary, encoding=encoding)
            )
            return stack.enter_context(text_stream)
        if isinstance(file.read(0), str):
            return cast(TextIO, file)
        return stack.enter_context(
            gzip_open(cast(BinaryIO, file), "rt", encoding=encoding)
        )

    @classmethod
    def encode_fasta(  # pylint: disable=too-many-arguments
        cls,
        source: FastaSource,
        output: FastaOutput,
        *,
        reference: FastaSource | None = None,
        filter_gaps: bool = False,
        encoding: str = "ascii",
        payload_encoding: str = "base64",
    ) -> None:
        """Write each FASTA contig as a text-encoded native frame.

        Preserve headers and leave caller streams open. Earlier records remain
        written if a later record fails.

        Args:
            source: Input accepted by read_fasta.
            output: Plain FASTA path or writable text stream.
            reference: Optional single-contig FASTA shared by all records.
            filter_gaps: Remove target gaps before encoding.
            encoding: Character encoding for files and compressed input streams.
            payload_encoding: Frame representation, base64 or hex.

        Raises:
            ValueError: If inputs conflict or a record cannot be encoded.
            OSError: If a file cannot be opened or read.
        """
        ref_seq = cls._prepare_fasta(
            source, output, reference, encoding, payload_encoding
        )

        def encode_record(sequence: str) -> str:
            frame = cls.encode(sequence, ref_seq, filter_gaps)
            if payload_encoding == "hex":
                return frame.hex()
            return base64.b64encode(frame).decode("ascii")

        cls._write_fasta(source, output, encoding, encode_record)

    @classmethod
    def decode_fasta(  # pylint: disable=too-many-arguments
        cls,
        source: FastaSource,
        output: FastaOutput,
        *,
        reference: FastaSource | None = None,
        max_decoded_length: int | None = None,
        encoding: str = "ascii",
        payload_encoding: str = "base64",
    ) -> None:
        """Write decoded FASTA records, retaining headers and caller-owned streams.

        Use AdaptiveSeqCodec for mixed codecs. Earlier records may have been
        written when a later frame fails.

        Args:
            source: Encoded FASTA path or stream accepted by read_fasta.
            output: Plain FASTA path or writable text stream.
            reference: Optional single-contig FASTA shared by all records.
            max_decoded_length: Maximum length per decoded contig.
            encoding: Character encoding for files and compressed input streams.
            payload_encoding: Frame representation used by encode_fasta.

        Raises:
            ValueError: If inputs conflict, the limit is invalid or decoding fails.
            OSError: If a file cannot be opened or read.
        """
        cls._validate_max_decoded_length(max_decoded_length)

        ref_seq = cls._prepare_fasta(
            source, output, reference, encoding, payload_encoding
        )

        def decode_record(payload: str) -> str:
            frame = cls._decode_fasta_payload(payload, payload_encoding)
            return cls.decode(frame, ref_seq, max_decoded_length)

        cls._write_fasta(source, output, encoding, decode_record)

    @classmethod
    def read_reference_fasta(
        cls, file: str | Path | TextIO | BinaryIO, encoding: str = "ascii"
    ) -> str:
        """Read the sole contig from a FASTA file or stream.

        Args:
            file: Path, text stream, or gzip-compressed binary stream.
            encoding: Character encoding for files and binary streams.

        Returns:
            The single contig sequence; an empty contig returns an empty string.

        Raises:
            ValueError: If the FASTA contains zero or multiple contigs, or has
                sequence data before its first header.
            OSError: If the file cannot be read or decompressed.
            LookupError: If the specified encoding is unknown.
            UnicodeDecodeError: If the data is invalid for the specified encoding.
        """
        with closing(cls.read_fasta(file, encoding)) as sequences:
            try:
                reference = next(sequences)
            except StopIteration as error:
                raise ValueError(
                    "Reference FASTA must contain exactly one contig"
                ) from error

            try:
                next(sequences)
            except StopIteration:
                return reference
            raise ValueError("Reference FASTA must contain exactly one contig")

    def __init_subclass__(cls, **kwargs):
        """Require subclasses to declare their own codec identity and spec.

        Raises:
            TypeError: If the subclass omits either declaration.
        """
        super().__init_subclass__(**kwargs)
        if "CODEC_ID" not in cls.__dict__:
            raise TypeError(f"{cls.__name__} must define 'CODEC_ID'")
        if "SPEC" not in cls.__dict__:
            raise TypeError(f"{cls.__name__} must define 'SPEC'")

    @staticmethod
    def _validate_max_decoded_length(max_decoded_length: int | None) -> None:
        """Reject invalid decoded-length limits."""
        if max_decoded_length is not None and (
            not isinstance(max_decoded_length, int)
            or isinstance(max_decoded_length, bool)
            or max_decoded_length < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")

    @staticmethod
    def validate_encode_args(
        spec: SeqCodecSpec,
        seqs: list[str],
        ref_seq: str | None,
        filter_gaps: bool,
        alphabet: Alphabet,
    ) -> tuple[list[tuple[bytes, Alphabet]], bytes | None]:
        """Validate a batch against codec spec and canonicalize it.

        Args:
            spec: Supported types and reference policy.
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
        if (
            alphabet != Alphabet.AUTO_DETECT
            and alphabet not in spec.supported_alphabets
        ):
            raise ValueError("Sequence type is not supported by this codec")
        if filter_gaps and not spec.supports_filter_gaps:
            raise ValueError("Filtering gaps is not supported by this codec")
        if len(seqs) > 1 and not spec.supports_batch:
            raise ValueError("Batch encoding is not supported by this codec")
        reference = SeqCodec._prepare_reference(spec, ref_seq)
        targets = [
            SeqCodec._prepare_target(spec, sequence, index, filter_gaps, alphabet)
            for index, sequence in enumerate(seqs)
        ]
        return targets, reference

    @staticmethod
    def _prepare_reference(spec: SeqCodecSpec, ref_seq: str | None) -> bytes | None:
        """Validate and normalize a reference against its codec policy.

        Raises:
            TypeError: If the reference has an invalid type.
            ValueError: If the reference is forbidden, missing or unsupported.
        """
        if ref_seq is not None and not isinstance(ref_seq, str):
            raise TypeError("Reference must be a string or None")
        if ref_seq is None and spec.ref_seq_mode == RefSeqMode.REQUIRED:
            raise ValueError("A reference sequence is required")
        if ref_seq is not None and spec.ref_seq_mode == RefSeqMode.FORBIDDEN:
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
            for allowed in spec.supported_alphabets
            if "-" not in ALPHABET_SYMBOLS_MAP[allowed]
        ):
            raise ValueError("Reference contains unsupported symbols")
        return reference

    @staticmethod
    def get_seq_hash(seq: str) -> bytes:
        """Return the first 16 SHA-256 bytes of a lowercase ASCII sequence.

        Gaps are retained. The sequence must fit a supported alphabet.

        Raises:
            TypeError: If the sequence is not a string.
            ValueError: If the sequence contains unsupported symbols.
        """
        if not isinstance(seq, str):
            raise TypeError("Sequence must be a string")
        try:
            canonical = seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Sequence must contain ASCII symbols") from error
        if not any(
            set(canonical.decode("ascii")) <= symbols
            for symbols in ALPHABET_SYMBOLS_MAP.values()
        ):
            raise ValueError("Sequence contains unsupported symbols")
        return sha256(canonical).digest()[:16]

    @staticmethod
    def _prepare_target(
        spec: SeqCodecSpec,
        sequence: str,
        index: int,
        filter_gaps: bool,
        alphabet: Alphabet,
    ) -> tuple[bytes, Alphabet]:
        """Canonicalize one target and determine its permitted alphabet.

        Raises:
            TypeError: If the sequence is not a string.
            ValueError: If its symbols or resolved alphabet are unsupported.
        """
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
        if alphabet not in spec.supported_alphabets:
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
        """Reject a single string or bytes where a batch is expected.

        Raises:
            TypeError: If the batch is a string or bytes.
        """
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

        Args:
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

        Args:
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
    def get_spec(cls) -> SeqCodecSpec:
        """Return the immutable spec description of the codec."""
        return cls.SPEC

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
        """Estimate the size of an encoded frame.

        Unless a codec documents otherwise, the estimate is approximate and is
        not a bound on the resulting frame size.
        """

    @staticmethod
    def _validate_target_codec(target_codec: type["SeqCodec"]) -> None:
        """Require a concrete sequence codec class for transcoding.

        Raises:
            TypeError: If the target is not a concrete sequence codec class.
        """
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
