"""Provide the DNA-COMPACT-based sequence compressor."""

from __future__ import annotations

import hashlib
import struct
from typing import NamedTuple


class DnaCompactSeqCompressor:  # pylint: disable=too-few-public-methods
    """Encapsulate the independent DNA-COMPACT-based compressor.

    Framing and first-pass matching are implemented; compression and
    decompression are not yet available. The implementation is based on Li P,
    Wang S, Kim J, Xiong H, Ohno-Machado L, et al. (2013), DNA-COMPACT: DNA
    COMpression Based on a Pattern-Aware Contextual Modeling Technique, PLoS
    ONE 8(11), e80377, doi:10.1371/journal.pone.0080377. Its format is not
    compatible with the original tool.
    """

    _MAGIC = b"DNAC"
    _VERSION = 1
    _REFERENCE_FREE = 0
    _REFERENCE_BASED = 1
    _ZERO_DIGEST = bytes(32)
    _HEADER = struct.Struct(">4sBBQQ32s32s")
    _CHECKSUM_SIZE = hashlib.sha256().digest_size
    _MIN_MATCH_LENGTH = 12
    _WINDOW_SIZE = 4096
    _COMPLEMENT = bytes.maketrans(b"acgtryswkmbdhvn", b"tgcayrswmkvhdbn")

    class _Frame(NamedTuple):
        """Represent a validated frame and its expected decoded content."""

        decoded_length: int
        decoded_digest: bytes
        payload: bytes

    class _Literal(NamedTuple):
        """Represent unmatched normalized sequence data."""

        data: bytes

    class _Match(NamedTuple):
        """Represent an exact match in a previously available sequence."""

        position: int
        length: int
        reverse: bool

    @classmethod
    def _find_match(
        cls, sequence: bytes, position: int, reference: bytes | None
    ) -> DnaCompactSeqCompressor._Match | None:
        """Find the best available forward or reverse-complement match."""
        seed = sequence[position : position + cls._MIN_MATCH_LENGTH]
        if len(seed) < cls._MIN_MATCH_LENGTH:
            return None

        source = sequence if reference is None else reference
        source_end = position if reference is None else len(source)
        source_start = max(0, source_end - cls._WINDOW_SIZE) if reference is None else 0
        best: DnaCompactSeqCompressor._Match | None = None
        # TODO: The paper does not specify tie-breaking or how to locate an
        # independent contig in its reference. Search the full reference and
        # break ties deterministically as documented in the issue report.
        orientations = (False, True) if reference is None else (False,)
        for reverse in orientations:
            if reverse and b"u" in seed:
                continue
            search_seed = seed.translate(cls._COMPLEMENT)[::-1] if reverse else seed
            found = source.find(search_seed, source_start, source_end)
            while found != -1:
                match = cls._extend_match(
                    sequence,
                    position,
                    source,
                    (source_start, source_end),
                    cls._Match(found, cls._MIN_MATCH_LENGTH, reverse),
                )
                if best is None or cls._match_rank(match, position) > cls._match_rank(
                    best, position
                ):
                    best = match
                found = source.find(search_seed, found + 1, source_end)
        return best

    @classmethod
    def _extend_match(
        cls,
        sequence: bytes,
        position: int,
        source: bytes,
        source_bounds: tuple[int, int],
        seed_match: DnaCompactSeqCompressor._Match,
    ) -> DnaCompactSeqCompressor._Match:
        """Extend an exact seed without crossing the available source bounds."""
        source_start, source_end = source_bounds
        length = seed_match.length
        anchor = (
            seed_match.position + length if seed_match.reverse else seed_match.position
        )
        while position + length < len(sequence):
            source_index = (
                anchor - length - 1 if seed_match.reverse else anchor + length
            )
            if source_index < source_start or source_index >= source_end:
                break
            symbol = source[source_index]
            if seed_match.reverse:
                if symbol == ord("u"):
                    break
                symbol = cls._COMPLEMENT[symbol]
            if symbol != sequence[position + length]:
                break
            length += 1
        start = anchor - length if seed_match.reverse else anchor
        return cls._Match(start, length, seed_match.reverse)

    @staticmethod
    def _match_rank(
        match: DnaCompactSeqCompressor._Match, position: int
    ) -> tuple[int, int, int, bool]:
        """Rank matches by length, proximity, source position and orientation."""
        return (
            match.length,
            -abs(match.position - position),
            -match.position,
            not match.reverse,
        )

    @classmethod
    def _encode_matches(
        cls, sequence: bytes, reference: bytes | None
    ) -> list[DnaCompactSeqCompressor._Literal | DnaCompactSeqCompressor._Match]:
        """Split a normalized sequence into literals and exact matches."""
        records: list[
            DnaCompactSeqCompressor._Literal | DnaCompactSeqCompressor._Match
        ] = []
        position = 0
        literal_start = 0
        while position < len(sequence):
            match = cls._find_match(sequence, position, reference)
            if match is None:
                position += 1
                continue
            if literal_start < position:
                records.append(cls._Literal(sequence[literal_start:position]))
            records.append(match)
            position += match.length
            literal_start = position
        if literal_start < len(sequence):
            records.append(cls._Literal(sequence[literal_start:]))
        return records

    @classmethod
    def _decode_matches(
        cls,
        records: list[
            DnaCompactSeqCompressor._Literal | DnaCompactSeqCompressor._Match
        ],
        expected_length: int,
        reference: bytes | None,
    ) -> bytes:
        """Reconstruct first-pass records without exceeding the expected length.

        Raises:
            ValueError: If records, source bounds or the reconstructed length
                are invalid.
        """
        if not cls._is_nonnegative_integer(expected_length):
            raise ValueError("Expected length must be a non-negative integer")
        output = bytearray()
        for record in records:
            if isinstance(record, cls._Literal):
                if not isinstance(record.data, bytes) or not record.data:
                    raise ValueError("Invalid literal record")
                if len(record.data) > expected_length - len(output):
                    raise ValueError("Decoded sequence exceeds expected length")
                output.extend(record.data)
                continue
            if not isinstance(record, cls._Match):
                raise ValueError("Invalid match record")
            output.extend(
                cls._decode_match(
                    record, output, expected_length - len(output), reference
                )
            )
        if len(output) != expected_length:
            raise ValueError("Decoded sequence length does not match the frame")
        return bytes(output)

    @staticmethod
    def _is_nonnegative_integer(value: object) -> bool:
        """Check an integer value without accepting Boolean values."""
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    @classmethod
    def _decode_match(
        cls,
        record: DnaCompactSeqCompressor._Match,
        output: bytearray,
        remaining: int,
        reference: bytes | None,
    ) -> bytes:
        """Validate and reconstruct a single first-pass match.

        Raises:
            ValueError: If the record, source bounds or remaining length is invalid.
        """
        if (
            not cls._is_nonnegative_integer(record.position)
            or not cls._is_nonnegative_integer(record.length)
            or record.length < cls._MIN_MATCH_LENGTH
            or not isinstance(record.reverse, bool)
        ):
            raise ValueError("Invalid match record")
        if record.length > remaining:
            raise ValueError("Decoded sequence exceeds expected length")
        source = output if reference is None else reference
        if record.position + record.length > len(source):
            raise ValueError("Match exceeds available source")
        if reference is None and record.position < max(
            0, len(output) - cls._WINDOW_SIZE
        ):
            raise ValueError("Match exceeds the sliding window")
        if reference is not None and record.reverse:
            raise ValueError("Reverse match is unsupported with a reference")
        data = bytes(source[record.position : record.position + record.length])
        if record.reverse:
            if b"u" in data:
                raise ValueError("Reverse match contains uracil")
            return data.translate(cls._COMPLEMENT)[::-1]
        return data

    @classmethod
    def _pack_frame(
        cls, sequence: bytes, payload: bytes, reference: bytes | None
    ) -> bytes:
        """Frame a payload with sequence and optional reference identities.

        Args:
            sequence: The normalized sequence represented by the payload.
            payload: Codec-specific compressed data.
            reference: The normalized reference, or None for reference-free data.

        Returns:
            A versioned frame with an integrity checksum.
        """
        mode = cls._REFERENCE_FREE if reference is None else cls._REFERENCE_BASED
        reference_digest = (
            cls._ZERO_DIGEST
            if reference is None
            else hashlib.sha256(reference).digest()
        )
        # TODO: The paper does not define framing; this independent format is a
        # best-guess design and is not compatible with the original tool.
        header = cls._HEADER.pack(
            cls._MAGIC,
            cls._VERSION,
            mode,
            len(sequence),
            len(payload),
            hashlib.sha256(sequence).digest(),
            reference_digest,
        )
        content = header + payload
        return content + hashlib.sha256(content).digest()

    @classmethod
    def _unpack_frame(
        cls, frame: bytes, max_decoded_length: int, reference: bytes | None
    ) -> DnaCompactSeqCompressor._Frame:
        """Validate a frame and return its payload and decoded-sequence metadata.

        The caller must validate the reconstructed sequence against the returned
        length and digest. The maximum applies before decoded data is allocated.

        Args:
            frame: The complete framed payload.
            max_decoded_length: Caller-supplied maximum decoded length in bytes.
            reference: The normalized reference, or None for reference-free data.

        Returns:
            The validated payload and the expected decoded sequence metadata.

        Raises:
            ValueError: If the limit, frame or supplied reference is invalid.
        """
        if isinstance(max_decoded_length, bool) or not isinstance(
            max_decoded_length, int
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        if max_decoded_length < 0:
            raise ValueError("Maximum decoded length must be a non-negative integer")
        if len(frame) < cls._HEADER.size + cls._CHECKSUM_SIZE:
            raise ValueError("Truncated sequence frame")

        magic, version, mode, decoded_length, payload_length, digest, ref_digest = (
            cls._HEADER.unpack_from(frame)
        )
        if (
            magic != cls._MAGIC
            or version != cls._VERSION
            or mode not in (cls._REFERENCE_FREE, cls._REFERENCE_BASED)
        ):
            raise ValueError("Unsupported sequence frame")
        if decoded_length > max_decoded_length:
            raise ValueError("Decoded sequence exceeds the supplied maximum")
        if len(frame) != cls._HEADER.size + payload_length + cls._CHECKSUM_SIZE:
            raise ValueError("Invalid sequence frame length")
        if (
            hashlib.sha256(frame[: -cls._CHECKSUM_SIZE]).digest()
            != frame[-cls._CHECKSUM_SIZE :]
        ):
            raise ValueError("Sequence frame checksum mismatch")

        if mode == cls._REFERENCE_FREE:
            if reference is not None or ref_digest != cls._ZERO_DIGEST:
                raise ValueError("Reference supplied for reference-free sequence frame")
        elif reference is None or hashlib.sha256(reference).digest() != ref_digest:
            raise ValueError("Missing or incorrect reference sequence")
        return cls._Frame(
            decoded_length, digest, frame[cls._HEADER.size : -cls._CHECKSUM_SIZE]
        )
