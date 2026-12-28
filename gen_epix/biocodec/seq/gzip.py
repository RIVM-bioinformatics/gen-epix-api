"""Provide GzipSeqCodec for normalized biological sequence compression."""

import gzip
import hashlib
import io
import zlib

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    RefSeqMode,
    SeqCodecId,
)
from gen_epix.biocodec.seq.seq_codec_spec import SeqCodecSpec
from gen_epix.biocodec.seq.seq_info import SeqInfo


class GzipSeqCodec(SeqCodec):
    """Encode and decode independent gzip-compressed biological sequences.

    Encoding normalizes case and removes gaps only when requested. Decoding
    preserves gaps. Gzip has no sequence metadata, so inspecting sequence
    properties requires decompressing the frame.
    """

    CODEC_ID = SeqCodecId.GZIP
    SPEC = SeqCodecSpec.for_framed_codec(
        codec_id=CODEC_ID,
        write_version=None,
        supported_alphabets=frozenset(ALPHABET_SYMBOLS_MAP),
        ref_seq_mode=RefSeqMode.FORBIDDEN,
    )

    _CHUNK_SIZE = 65536
    _INVALID_SEQUENCE_SYMBOLS_MESSAGE = "Sequence contains invalid symbols"

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Estimate gzip bytes from uncompressed length and frame overhead.

        Raises:
            TypeError: If the sequence or filter option has an invalid type.
            ValueError: If the reference or sequence is invalid.
        """
        cls._encode_many([], ref_seq, filter_gaps)
        if not isinstance(seq, str):
            raise TypeError("Sequences must be strings")
        try:
            normalized = cls._normalize(seq.encode("ascii"), filter_gaps)
        except UnicodeEncodeError as error:
            raise ValueError(cls._INVALID_SEQUENCE_SYMBOLS_MESSAGE) from error
        return len(normalized) + 20

    @classmethod
    def _normalize(cls, seq: bytes, filter_gaps: bool) -> bytes:
        """Normalize and validate decoded ASCII symbols, optionally removing gaps.

        Raises:
            ValueError: If the sequence contains unsupported symbols.
        """
        normalized = seq.lower()
        if filter_gaps:
            normalized = normalized.replace(b"-", b"")
        try:
            symbols = set(normalized.decode("ascii"))
        except UnicodeDecodeError as error:
            raise ValueError(cls._INVALID_SEQUENCE_SYMBOLS_MESSAGE) from error
        if (
            symbols
            - ALPHABET_SYMBOLS_MAP[Alphabet.PROTEIN_EXTENDED_AMBIGUOUS_STOP_GAPPED]
        ):
            raise ValueError(cls._INVALID_SEQUENCE_SYMBOLS_MESSAGE)
        return normalized

    @classmethod
    def _encode_many(
        cls, seqs: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        """Compress sequences independently as gzip streams.

        Args:
            seqs: Biological sequences.
            ref_seq: Must be None; gzip does not use a reference.
            filter_gaps: Remove alignment gaps before encoding.

        Returns:
            One gzip stream per input sequence.

        Raises:
            TypeError: If sequences or filter_gaps have invalid types.
            ValueError: If a reference or invalid sequence is supplied.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if ref_seq is not None:
            raise ValueError("Gzip does not use a reference sequence")
        frames = []
        for seq in seqs:
            if not isinstance(seq, str):
                raise TypeError("Sequences must be strings")
            try:
                normalized = cls._normalize(seq.encode("ascii"), filter_gaps)
            except UnicodeEncodeError as error:
                raise ValueError(cls._INVALID_SEQUENCE_SYMBOLS_MESSAGE) from error
            frames.append(gzip.compress(normalized, mtime=0))
        return frames

    @classmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decompress sequences and normalize case.

        Args:
            seqs: Gzip streams in their original order.
            ref_seq: Must be None; gzip does not use a reference.
            max_decoded_length: Maximum normalized length per stream, or None.

        Returns:
            Lowercase sequences, retaining gaps.

        Raises:
            TypeError: If sequences or their elements have invalid types.
            ValueError: If a reference, length limit, gzip stream, or content is invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        if ref_seq is not None:
            raise ValueError("Gzip does not use a reference sequence")
        cls._validate_max_decoded_length(max_decoded_length)
        return [cls._decode_frame(frame, max_decoded_length)[0] for frame in seqs]

    @classmethod
    def _decode_frame(
        cls, frame: bytes, max_decoded_length: int | None, filter_gaps: bool = False
    ) -> tuple[str, bool]:
        """Decode a gzip stream and indicate whether normalization changed it.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the stream, decoded content or size is invalid.
        """
        if not isinstance(frame, bytes):
            raise TypeError("Compressed sequences must be bytes")
        if not frame.startswith(b"\x1f\x8b"):
            raise ValueError("Invalid gzip sequence frame")
        content = bytearray()
        changed = False
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(frame), mode="rb") as stream:
                while chunk := stream.read(cls._CHUNK_SIZE):
                    normalized = cls._normalize(chunk, filter_gaps)
                    changed = changed or normalized != chunk
                    content.extend(normalized)
                    if (
                        max_decoded_length is not None
                        and len(content) > max_decoded_length
                    ):
                        raise ValueError("Decoded sequence exceeds maximum length")
        except (OSError, EOFError, zlib.error) as error:
            raise ValueError("Invalid gzip sequence frame") from error
        return content.decode("ascii"), changed

    @classmethod
    def normalize_frame(
        cls, frame: bytes, max_decoded_length: int | None = None
    ) -> tuple[str, bytes]:
        """Return normalized content and preserve an already canonical frame.

        Args:
            frame: Gzip stream containing a biological sequence.
            max_decoded_length: Maximum normalized length, or None.

        Returns:
            The normalized sequence and a gzip frame containing that sequence,
            without original filenames or timestamps in any member.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the limit, frame, or sequence is invalid.
        """
        cls._validate_max_decoded_length(max_decoded_length)
        seq, changed = cls._decode_frame(frame, max_decoded_length, filter_gaps=True)
        changed = changed or not cls._has_canonical_headers(frame)
        return seq, cls.encode(seq) if changed else frame

    @staticmethod
    def _has_canonical_headers(frame: bytes) -> bool:
        """Check metadata on all members of an already validated gzip stream."""
        remaining = frame
        while remaining:
            remaining = remaining.lstrip(b"\0")
            if not remaining:
                return True
            if remaining[3] & 8 or remaining[4:8] != bytes(4):
                return False
            decoder = zlib.decompressobj(wbits=31)
            pending = remaining
            while not decoder.eof:
                decoder.decompress(pending, max_length=65536)
                pending = decoder.unconsumed_tail
                if not decoder.eof and not pending:
                    raise ValueError("Incomplete gzip member")
            remaining = decoder.unused_data
        return True

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Decompress a frame and calculate its normalized length and hash."""
        seq = cls.decode(encoded_seq).encode("ascii")
        return SeqInfo(
            codec_id=cls.CODEC_ID,
            encoded_size=len(encoded_seq),
            decoded_size=len(seq),
            shape=(len(seq),),
            is_lossless=True,
            seq_hash=hashlib.sha256(seq).digest()[:16],
            ref_based=False,
            dependencies=(),
        )

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect gzip metadata, optionally decoding to compute content identity.

        Args:
            encoded_seq: A gzip sequence frame.
            decode: Whether to reconstruct content to obtain its identity.

        Returns:
            Unverified metadata; content properties are unknown without decoding.

        Raises:
            TypeError: If the frame or decode flag has an invalid type.
            ValueError: If the header or requested decoded content is invalid.
        """
        if not isinstance(encoded_seq, bytes):
            raise TypeError("Sequence frame must be bytes")
        if not isinstance(decode, bool):
            raise TypeError("decode must be a boolean")
        GzipSeqCodec._validate_header(encoded_seq)
        if decode:
            return GzipSeqCodec.get_seq_info(encoded_seq)
        return SeqInfo(
            codec_id=GzipSeqCodec.CODEC_ID,
            encoded_size=len(encoded_seq),
            is_lossless=True,
            dependencies=(),
            ref_based=False,
        )

    @staticmethod
    def _validate_header(frame: bytes) -> None:
        """Validate a gzip member header without inflating its payload.

        Raises:
            ValueError: If a header field or header checksum is invalid.
        """
        if len(frame) < 18 or frame[:3] != b"\x1f\x8b\x08" or frame[3] & 0xE0:
            raise ValueError("Invalid gzip sequence header")
        flags = frame[3]
        position = 10
        trailer_start = len(frame) - 8
        if flags & 4:
            position = GzipSeqCodec._skip_extra_field(frame, position, trailer_start)
        position = GzipSeqCodec._skip_optional_fields(
            frame, position, trailer_start, flags
        )
        if flags & 2:
            GzipSeqCodec._validate_header_checksum(frame, position, trailer_start)

    @staticmethod
    def _skip_extra_field(frame: bytes, position: int, trailer_start: int) -> int:
        """Advance past the gzip extra field after checking its bounds."""
        if position + 2 > trailer_start:
            raise ValueError("Truncated gzip extra field")
        length = int.from_bytes(frame[position : position + 2], "little")
        position += 2 + length
        if position > trailer_start:
            raise ValueError("Truncated gzip extra field")
        return position

    @staticmethod
    def _skip_optional_fields(
        frame: bytes, position: int, trailer_start: int, flags: int
    ) -> int:
        """Advance past optional NUL-terminated gzip header fields."""
        for flag in (8, 16):
            if flags & flag:
                terminator = frame.find(b"\0", position, trailer_start)
                if terminator < 0:
                    raise ValueError("Unterminated gzip header field")
                position = terminator + 1
        return position

    @staticmethod
    def _validate_header_checksum(
        frame: bytes, position: int, trailer_start: int
    ) -> None:
        """Validate the optional gzip header checksum."""
        if position + 2 > trailer_start:
            raise ValueError("Truncated gzip header checksum")
        expected = int.from_bytes(frame[position : position + 2], "little")
        if zlib.crc32(frame[:position]) & 0xFFFF != expected:
            raise ValueError("Invalid gzip header checksum")
