"""Provide gzip compression for normalized nucleotide sequences."""

import gzip
import hashlib
import io
import zlib
from uuid import UUID

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.seq_info import SeqInfo


class GzipSeqCodec(SeqCodec):
    """Encode and decode independent gzip-compressed IUPAC sequences.

    Encoding normalizes case and removes gaps only when requested. Decoding also
    removes gaps from existing gzip streams. Gzip has no sequence metadata, so
    inspecting a frame requires decompressing it.
    """

    _IUPAC = frozenset(b"acgturyswkmbdhvn")
    _CHUNK_SIZE = 65536

    @classmethod
    def _normalize(cls, sequence: bytes, filter_gaps: bool) -> bytes:
        normalized = sequence.lower()
        if filter_gaps:
            normalized = normalized.replace(b"-", b"")
        if set(normalized) - cls._IUPAC:
            raise ValueError("Sequence contains invalid IUPAC characters")
        return normalized

    @classmethod
    def encode(
        cls, sequences: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        """Compress sequences independently as gzip streams.

        Args:
            sequences: DNA or RNA IUPAC sequences.
            ref_seq: Must be None; gzip does not use a reference.
            filter_gaps: Remove alignment gaps before encoding.

        Returns:
            One gzip stream per input sequence.

        Raises:
            TypeError: If sequences or filter_gaps have invalid types.
            ValueError: If a reference or invalid sequence is supplied.
        """
        if not isinstance(sequences, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if ref_seq is not None:
            raise ValueError("Gzip does not use a reference sequence")
        frames = []
        for sequence in sequences:
            if not isinstance(sequence, str):
                raise TypeError("Sequences must be strings")
            try:
                normalized = cls._normalize(sequence.encode("ascii"), filter_gaps)
            except UnicodeEncodeError as error:
                raise ValueError(
                    "Sequence contains invalid IUPAC characters"
                ) from error
            frames.append(gzip.compress(normalized, mtime=0))
        return frames

    @classmethod
    def decode(
        cls,
        sequences: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decompress sequences, normalize case, and remove alignment gaps.

        Args:
            sequences: Gzip streams in their original order.
            ref_seq: Must be None; gzip does not use a reference.
            max_decoded_length: Maximum normalized length per stream, or None.

        Returns:
            Lowercase, ungapped sequences.

        Raises:
            TypeError: If sequences or their elements have invalid types.
            ValueError: If a reference, length limit, gzip stream, or content is invalid.
        """
        if not isinstance(sequences, list):
            raise TypeError("Sequences must be a list")
        if ref_seq is not None:
            raise ValueError("Gzip does not use a reference sequence")
        if max_decoded_length is not None and (
            not isinstance(max_decoded_length, int)
            or isinstance(max_decoded_length, bool)
            or max_decoded_length < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        return [cls._decode_frame(frame, max_decoded_length)[0] for frame in sequences]

    @classmethod
    def _decode_frame(
        cls, frame: bytes, max_decoded_length: int | None
    ) -> tuple[str, bool]:
        if not isinstance(frame, bytes):
            raise TypeError("Compressed sequences must be bytes")
        if not frame.startswith(b"\x1f\x8b"):
            raise ValueError("Invalid gzip sequence frame")
        content = bytearray()
        changed = False
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(frame), mode="rb") as stream:
                while chunk := stream.read(cls._CHUNK_SIZE):
                    normalized = cls._normalize(chunk, True)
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
        """Return normalized content and preserve the frame when already canonical.

        Args:
            frame: Gzip stream containing a nucleotide sequence.
            max_decoded_length: Maximum normalized length, or None.

        Returns:
            The normalized sequence and a gzip frame containing that sequence.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the limit, frame, or sequence is invalid.
        """
        if max_decoded_length is not None and (
            not isinstance(max_decoded_length, int)
            or isinstance(max_decoded_length, bool)
            or max_decoded_length < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        sequence, changed = cls._decode_frame(frame, max_decoded_length)
        return sequence, cls.encode([sequence])[0] if changed else frame

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Decompress a frame and calculate its normalized length and hash."""
        sequence = cls.decode([encoded_seq])[0].encode("ascii")
        return SeqInfo(
            len(sequence), UUID(bytes=hashlib.sha256(sequence).digest()[:16]), None
        )
