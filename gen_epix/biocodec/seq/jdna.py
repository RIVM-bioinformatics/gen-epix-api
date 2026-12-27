"""Provide JdnaSeqCodec, an independently framed reference-based sequence codec."""

# Keep the codec's tightly coupled matching and record-format implementation together.
# pylint: disable=too-many-lines

from __future__ import annotations

import binascii
import gzip
import hashlib
import struct
import zlib
from uuid import UUID

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import RefSeqMode, SeqCodecId
from gen_epix.biocodec.seq.seq_codec_capability import (
    NUCLEOTIDE_ALPHABETS,
    SeqCodecCapability,
)
from gen_epix.biocodec.seq.seq_info import SeqInfo


class JdnaSeqCodec(SeqCodec):
    """Encapsulates independently framed, reference-based nucleotide compression.

    The encoder uses the on-demand indexing method described by Alves et al.
    (2015), doi:10.1371/journal.pone.0132460. The compressed bytes use a
    custom format, not the published JDNA tool's file format: each sequence
    has a versioned frame containing GZIP-compressed, packed records, sequence
    and reference digests, and a frame checksum. The published tool cannot
    decode these frames. Decoding requires the same reference used to encode.

    The codec accepts the full IUPAC nucleotide alphabet, normalizes case, and
    can optionally remove target gaps. It can match distant reference regions,
    exact circular rotations, and reverse-complement spans, and resynchronize
    after large insertions or deletions. It builds sparse reference indexes
    lazily, reuses them across sequences, and compares local record costs when
    choosing copies, substitutions, runs, and literals.

    Decoding checks frame integrity, the reference and decoded sequence
    digests, and any requested decoded-length limit without rebuilding the
    index. Metadata is untrusted until the frame is fully decoded; checksums
    and digests do not authenticate its origin.
    """

    CODEC_ID = SeqCodecId.JDNA
    CAPABILITY = SeqCodecCapability.for_framed_codec(
        codec_id=CODEC_ID,
        write_version=1,
        alphabets=NUCLEOTIDE_ALPHABETS,
        ref_seq_mode=RefSeqMode.REQUIRED,
    )
    # Codebook order is part of the packed-record wire format.
    _CODES = {symbol: index for index, symbol in enumerate(b"acgturyswkmbdhvn")}
    _DECODE_CODES = bytes(_CODES)
    _LITERAL_HEX = bytes.maketrans(_DECODE_CODES, b"0123456789abcdef")
    _HEX_LITERAL = bytes.maketrans(b"0123456789abcdef", _DECODE_CODES)
    _COMPLEMENT = bytes.maketrans(_DECODE_CODES, b"tgcaayrswmkvhdbn")
    _HEADER = struct.Struct(">4sBBQQ32s32s")
    _CHECKSUM_SIZE = 32
    _BLOCK_SIZE = 250_000_000
    _SEED = 22
    _LOCAL_WINDOW = 120
    _INDEX_WINDOW = 200
    _GLOBAL_SEED = 19
    _GLOBAL_STRIDE = 64
    _GLOBAL_CANDIDATES = 8
    _GLOBAL_LOOKAHEAD = 128
    _GLOBAL_NEIGHBORHOODS = (1024, 8192, 65536)
    _MATCH_CHUNK_SIZE = 1024
    _CHUNK_SIZE = 8192
    _MAX_UINT = (1 << 64) - 1

    @staticmethod
    def _normalize(seq: str, filter_gaps: bool = False) -> bytes:
        """Normalize a nucleotide sequence to lowercase ASCII bytes.

        Args:
            seq: The nucleotide sequence to normalize.
            filter_gaps: Whether to remove gap characters ('-').

        Raises:
            TypeError: If the sequence is not a string.
            ValueError: If the sequence contains invalid IUPAC symbols.

        Returns:
            The normalized sequence as lowercase ASCII bytes.
        """
        if not isinstance(seq, str):
            raise TypeError("Sequences must be strings")
        try:
            normalized_seq = seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Sequence contains invalid IUPAC symbols") from error
        if filter_gaps:
            normalized_seq = normalized_seq.replace(b"-", b"")
        if normalized_seq.translate(None, JdnaSeqCodec._DECODE_CODES):
            raise ValueError("Sequence contains invalid IUPAC symbols")
        return normalized_seq

    @staticmethod
    def _check_limit(limit: int | None) -> None:
        """Reject invalid decoded-length limits.

        Raises:
            ValueError: If the limit is not a non-negative integer or None.
        """
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or limit < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")

    @staticmethod
    def _varint(value: int) -> bytes:
        """Encode a non-negative integer as an unsigned 64-bit LEB128 value.

        Raises:
            ValueError: If the value is outside the 64-bit range.
        """
        if not 0 <= value <= JdnaSeqCodec._MAX_UINT:
            raise ValueError("Record integer exceeds 64 bits")
        output = bytearray()
        while value >= 128:
            output.append((value & 127) | 128)
            value >>= 7
        output.append(value)
        return bytes(output)

    @staticmethod
    def _integer_cost(value: int) -> int:
        return max(1, (value.bit_length() + 6) // 7)

    @staticmethod
    def _literal_cost(length: int) -> int:
        return (
            0
            if not length
            else 1 + JdnaSeqCodec._integer_cost(length) + (length + 1) // 2
        )

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Estimate frame bytes using packed literals and framing overhead.

        Args:
            seq: The nucleotide sequence to encode.
            ref_seq: The reference sequence for delta encoding.
            filter_gaps: Whether to remove gap characters ('-') from the sequence.

        Returns:
            The estimated size of the encoded frame in bytes.
        """
        cls._encode_many([], ref_seq, filter_gaps)
        ascii_seq = cls._normalize(seq, filter_gaps)
        return (
            cls._HEADER.size
            + cls._CHECKSUM_SIZE
            + 20
            + cls._literal_cost(len(ascii_seq))
        )

    @staticmethod
    def _copy_cost(ref_cursor: int, ref_pos: int, length: int) -> int:
        """Calculate the cost of copying a sequence segment from the reference.

        Args:
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to copy from.
            length: Length of the segment to copy.

        Returns:
            The estimated cost in bytes of the copy operation.
        """
        delta = ref_pos - ref_cursor
        encoded_delta = 2 * delta if delta >= 0 else -2 * delta - 1
        return (
            1
            + JdnaSeqCodec._integer_cost(encoded_delta)
            + JdnaSeqCodec._integer_cost(length)
        )

    @staticmethod
    def _literal(output: bytearray, ascii_seq: bytes) -> None:
        """Encode a literal sequence segment into the output bytearray.

        Args:
            output: The bytearray to append the encoded literal to.
            ascii_seq: The normalized ASCII sequence segment to encode.

        """
        if not ascii_seq:
            return
        output.append(2)
        output.extend(JdnaSeqCodec._varint(len(ascii_seq)))
        # Map each nucleotide to a nibble, padding the last byte when needed.
        for index in range(0, len(ascii_seq), JdnaSeqCodec._CHUNK_SIZE):
            hexadecimal = ascii_seq[index : index + JdnaSeqCodec._CHUNK_SIZE].translate(
                JdnaSeqCodec._LITERAL_HEX
            )
            if len(hexadecimal) % 2:
                hexadecimal += b"0"
            output.extend(binascii.unhexlify(hexadecimal))

    @staticmethod
    def _extend_match(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        target_pos: int,
        ref_pos: int,
        end: int,
        seed: int,
    ) -> int:
        """Extend a match between target and reference sequences.

        Args:
            ascii_seq: The target sequence.
            ascii_ref_seq: The reference sequence.
            target_pos: Starting position in the target sequence.
            ref_pos: Starting position in the reference sequence.
            end: End position in the target sequence.
            seed: Initial match length.

        Returns:
            The length of the extended match.
        """
        length = seed
        max_length = min(end - target_pos, len(ascii_ref_seq) - ref_pos)
        # Compare whole chunks first, then locate the exact mismatch byte.
        while (
            length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length
            and ascii_seq[
                target_pos + length : target_pos
                + length
                + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
            == ascii_ref_seq[
                ref_pos + length : ref_pos + length + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
        ):
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        # Compare remaining nucleotides one by one to extend the match as far as possible.
        while (
            length < max_length
            and ascii_seq[target_pos + length] == ascii_ref_seq[ref_pos + length]
        ):
            length += 1
        return length

    @staticmethod
    def _extend_reverse_match(
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        target_pos: int,
        ref_pos: int,
        end: int,
    ) -> int:
        """Extend a match in the reverse direction between target and reference sequences.

        Args:
            ascii_seq: The target sequence.
            ascii_ref_seq: The reference sequence.
            target_pos: Starting position in the target sequence.
            ref_pos: Starting position in the reference sequence.
            end: End position in the target sequence.

        Returns:
            The length of the extended reverse match.
        """
        length = JdnaSeqCodec._GLOBAL_SEED
        max_length = min(end - target_pos, ref_pos + JdnaSeqCodec._GLOBAL_SEED)
        # Move backward through the reference while the target moves forward.
        while length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length:
            ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length
            if (
                ascii_seq[
                    target_pos + length : target_pos
                    + length
                    + JdnaSeqCodec._MATCH_CHUNK_SIZE
                ]
                != ascii_ref_seq[
                    ref_end - JdnaSeqCodec._MATCH_CHUNK_SIZE : ref_end
                ].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            ):
                break
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        # Compare remaining nucleotides one by one to extend the reverse match as far as possible.
        while length < max_length:
            ref_pos_next = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length - 1
            if (
                ascii_seq[target_pos + length]
                != JdnaSeqCodec._COMPLEMENT[ascii_ref_seq[ref_pos_next]]
            ):
                break
            length += 1
        return length

    @staticmethod
    def _write_copy(
        records: bytearray, ref_cursor: int, ref_pos: int, length: int, *, reverse: bool
    ) -> int:
        """Write a copy operation to the records.

        Args:
            records: The bytearray to append the copy operation to.
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to copy from.
            length: Length of the sequence to copy.
            reverse: Whether the copy is in the reverse direction.

        Returns:
            The new reference cursor position after the copy.
        """
        delta = ref_pos - ref_cursor
        records.append(4 if reverse else 0)
        # Zigzag encoding keeps small positive and negative cursor deltas compact.
        records.extend(
            JdnaSeqCodec._varint(2 * delta if delta >= 0 else -2 * delta - 1)
        )
        records.extend(JdnaSeqCodec._varint(length))
        return ref_pos + length

    @staticmethod
    def _emit_match(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        records: bytearray,
        ascii_seq: bytes,
        pending: int,
        target_pos: int,
        ref_cursor: int,
        ref_pos: int,
        length: int,
        *,
        reverse: bool,
        snp: bool = False,
    ) -> tuple[int, int]:
        """Emit a match operation, optionally using a SNP optimization.

        Args:
            records: The bytearray to append operations to.
            ascii_seq: The target sequence.
            pending: Position of the first pending base in the target sequence.
            target_pos: Current position in the target sequence.
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to match against.
            length: Length of the match.
            reverse: Whether the match is in the reverse direction.
            snp: Whether SNP optimization is allowed.

        Returns:
            A tuple of the new reference cursor and the new target position.
        """
        prefix_length = target_pos - pending
        # Contiguous matches need no pending literal or reference displacement.
        if prefix_length == 0 and ref_pos == ref_cursor:
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor, ref_pos, length, reverse=reverse
                ),
                target_pos + length,
            )
        # Encode a single aligned difference as a substitution before the copy.
        if snp and prefix_length == 1 and ref_pos == ref_cursor + 1 and length >= 5:
            records.extend((1, JdnaSeqCodec._CODES[ascii_seq[pending]]))
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor + 1, ref_pos, length, reverse=False
                ),
                target_pos + length,
            )
        # Compare keeping the whole span literal with literal, substitution and copy.
        literal_cost = JdnaSeqCodec._literal_cost(prefix_length + length)
        copy_cost = JdnaSeqCodec._literal_cost(prefix_length) + JdnaSeqCodec._copy_cost(
            ref_cursor, ref_pos, length
        )
        use_snp = False
        if snp:
            snp_cost = (
                JdnaSeqCodec._literal_cost(prefix_length - 1)
                + 2
                + JdnaSeqCodec._copy_cost(ref_cursor + 1, ref_pos, length)
            )
            if snp_cost <= copy_cost:
                copy_cost = snp_cost
                use_snp = True
        # Leave the span pending when a copy would cost more than a literal.
        if literal_cost < copy_cost:
            return ref_cursor, pending
        if use_snp:
            JdnaSeqCodec._literal(records, ascii_seq[pending : target_pos - 1])
            records.extend((1, JdnaSeqCodec._CODES[ascii_seq[target_pos - 1]]))
            ref_cursor += 1
        else:
            JdnaSeqCodec._literal(records, ascii_seq[pending:target_pos])
        # Encode the copy operation after handling the literal and substitution cases.
        ref_cursor = JdnaSeqCodec._write_copy(
            records, ref_cursor, ref_pos, length, reverse=reverse
        )
        return ref_cursor, target_pos + length

    class _SparseIndex:
        """Build and reuse a bounded-occurrence reference index on demand."""

        # pylint: disable=protected-access

        def __init__(self, ascii_ref_seq: bytes) -> None:
            self.ascii_ref_seq = ascii_ref_seq
            self.positions: dict[bytes, list[int]] | None = None
            self.canonical_positions: dict[bytes, list[tuple[int, bool]]] | None = None

        def get_positions(self) -> dict[bytes, list[int]]:
            """Return the lazily built forward reference index."""
            if self.positions is None:
                self.positions = {}
                # Sample the reference at a fixed stride and cap repetitive seeds.
                for position in range(
                    0,
                    len(self.ascii_ref_seq) - JdnaSeqCodec._GLOBAL_SEED + 1,
                    JdnaSeqCodec._GLOBAL_STRIDE,
                ):
                    key = self.ascii_ref_seq[
                        position : position + JdnaSeqCodec._GLOBAL_SEED
                    ]
                    occurrences = self.positions.setdefault(key, [])
                    if len(occurrences) < JdnaSeqCodec._GLOBAL_CANDIDATES:
                        occurrences.append(position)
            return self.positions

        def get_canonical_positions(self) -> dict[bytes, list[tuple[int, bool]]]:
            """Return the lazily built orientation-aware reference index."""
            if self.canonical_positions is None:
                self.canonical_positions = {}
                for position in range(
                    0,
                    len(self.ascii_ref_seq) - JdnaSeqCodec._GLOBAL_SEED + 1,
                    JdnaSeqCodec._GLOBAL_STRIDE,
                ):
                    forward = self.ascii_ref_seq[
                        position : position + JdnaSeqCodec._GLOBAL_SEED
                    ]
                    # Reverse-complement matching cannot distinguish u from t.
                    if b"u" in forward:
                        continue
                    reverse = forward.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                    # A shared canonical key groups both orientations of a seed.
                    key = min(forward, reverse)
                    occurrences = self.canonical_positions.setdefault(key, [])
                    if len(occurrences) < JdnaSeqCodec._GLOBAL_CANDIDATES:
                        occurrences.append((position, forward == key))
            return self.canonical_positions

        def find(  # pylint: disable=too-many-locals
            self, ascii_seq: bytes, cursor: int, ref_cursor: int, end: int
        ) -> tuple[tuple[int, int, int] | None, int]:
            """Find a verified relocation within a bounded target scan.

            Args:
                ascii_seq: Normalized target sequence.
                cursor: Start of the target scan.
                ref_cursor: Current reference position.
                end: Exclusive target block boundary.

            Returns:
                An optional target position, reference position and match length,
                plus the next target position to probe.
            """
            search_end = min(
                cursor + JdnaSeqCodec._GLOBAL_LOOKAHEAD,
                end - JdnaSeqCodec._GLOBAL_SEED + 1,
            )
            if (
                cursor >= search_end
                or len(self.ascii_ref_seq) < JdnaSeqCodec._GLOBAL_SEED
            ):
                return None, max(cursor + 1, search_end)
            # Select the best nearby anchor before extending candidate matches.
            index = self.get_positions()
            anchor_pos = cursor
            anchor_rank: tuple[int, int, int] | None = None
            anchor_positions: list[int] = []
            for target_pos in range(cursor, search_end):
                key = ascii_seq[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
                positions = index.get(key)
                if not positions:
                    continue
                for ref_pos in positions:
                    distance = abs(ref_pos - ref_cursor)
                    # Prefer nearby, less repetitive anchors, then earlier targets.
                    neighborhood = sum(
                        distance > limit for limit in JdnaSeqCodec._GLOBAL_NEIGHBORHOODS
                    )
                    rank = (neighborhood, len(positions), target_pos)
                    # Evaluate the candidate anchor based on neighborhood, repetitiveness, and target position.
                    if anchor_rank is None or rank < anchor_rank:
                        anchor_rank = rank
                        anchor_pos = target_pos
                        anchor_positions = [ref_pos]
                    elif rank == anchor_rank:
                        anchor_positions.append(ref_pos)
                if anchor_rank == (0, 1, target_pos):
                    break
            if not anchor_positions:
                return None, search_end
            # Rank verified matches by length, expected displacement and position.
            best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
            for ref_pos in anchor_positions:
                length = JdnaSeqCodec._extend_match(
                    ascii_seq,
                    self.ascii_ref_seq,
                    anchor_pos,
                    ref_pos,
                    end,
                    JdnaSeqCodec._GLOBAL_SEED,
                )
                rank = (
                    -length,
                    abs(ref_pos - ref_cursor - (anchor_pos - cursor)),
                    ref_pos,
                )
                if best is None or rank < best[0]:
                    best = rank, (anchor_pos, ref_pos, length)
            assert best is not None
            return best[1], anchor_pos + 1

        def find_reverse(  # pylint: disable=too-many-locals
            self, ascii_seq: bytes, cursor: int, ref_cursor: int, end: int
        ) -> tuple[int, int, int] | None:
            """Find a bounded, symbol-verified reverse-complement anchor."""
            search_end = min(
                cursor + JdnaSeqCodec._GLOBAL_LOOKAHEAD,
                end - JdnaSeqCodec._GLOBAL_SEED + 1,
            )
            if (
                cursor >= search_end
                or len(self.ascii_ref_seq) < JdnaSeqCodec._GLOBAL_SEED
            ):
                return None
            # Locate candidate reverse-complement seeds before extending them.
            index = self.get_canonical_positions()
            anchor_pos = cursor
            anchor_positions: list[int] | None = None
            for target_pos in range(cursor, search_end):
                seed = ascii_seq[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
                if b"u" in seed:
                    continue
                reverse = seed.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                key = min(seed, reverse)
                candidates = index.get(key)
                if candidates is None:
                    continue
                # A canonical-key hit still needs an exact reverse-strand check.
                positions = [
                    position
                    for position, _ in candidates
                    if self.ascii_ref_seq[
                        position : position + JdnaSeqCodec._GLOBAL_SEED
                    ].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                    == seed
                ]
                if positions and (
                    anchor_positions is None or len(positions) < len(anchor_positions)
                ):
                    anchor_pos, anchor_positions = target_pos, positions
                    if len(positions) == 1:
                        break
            if anchor_positions is None:
                return None
            # Evaluate each candidate anchor position and select the best one based on extension length and proximity to the reference cursor.
            best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
            for position in anchor_positions:
                length = JdnaSeqCodec._extend_reverse_match(
                    ascii_seq, self.ascii_ref_seq, anchor_pos, position, end
                )
                ref_pos = position + JdnaSeqCodec._GLOBAL_SEED - length
                rank = (-length, abs(ref_pos - ref_cursor), ref_pos)
                if best is None or rank < best[0]:
                    best = rank, (anchor_pos, ref_pos, length)
            assert best is not None
            return best[1]

    @staticmethod
    def _initial_anchor_votes(  # pylint: disable=too-many-locals
        ascii_seq: bytes, sparse_index: JdnaSeqCodec._SparseIndex
    ) -> dict[tuple[bool, int], int]:
        """Compute initial anchor votes for the target sequence against the sparse index.

        Args:
            ascii_seq: The normalized ASCII target sequence.
            sparse_index: The sparse index of the reference sequence.

        Returns:
            A dictionary mapping (is_reverse, position) to vote counts.
        """
        ascii_ref_seq = sparse_index.ascii_ref_seq
        ref_seq_length = len(ascii_ref_seq)
        forward_index = sparse_index.get_positions()
        canonical_index = sparse_index.get_canonical_positions()
        last_seed = len(ascii_seq) - JdnaSeqCodec._GLOBAL_SEED
        target_positions: set[int] = set()
        # Vote from windows near the beginning, middle and end of the target.
        for window_start in (
            0,
            last_seed // 2,
            max(0, last_seed - JdnaSeqCodec._GLOBAL_STRIDE + 1),
        ):
            target_positions.update(
                range(
                    window_start,
                    min(window_start + JdnaSeqCodec._GLOBAL_STRIDE, last_seed + 1),
                )
            )
        # Evaluate the candidate anchor positions to ensure they are within valid bounds of the reference sequence.
        votes: dict[tuple[bool, int], int] = {}
        for target_pos in sorted(target_positions):
            seed = ascii_seq[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
            for ref_pos in forward_index.get(seed) or ():
                # Modulo arithmetic groups seeds supporting the same rotation.
                start = (ref_pos - target_pos) % ref_seq_length
                key = False, start
                votes[key] = votes.get(key, 0) + 1
            if b"u" in seed:
                continue
            reverse = seed.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            for ref_pos, _ in canonical_index.get(min(seed, reverse)) or ():
                if (
                    ascii_ref_seq[ref_pos : ref_pos + JdnaSeqCodec._GLOBAL_SEED]
                    != reverse
                ):
                    continue
                ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED + target_pos
                key = True, ref_end
                votes[key] = votes.get(key, 0) + 1
        return votes

    @staticmethod
    def _encode_initial_anchor(
        ascii_seq: bytes, sparse_index: JdnaSeqCodec._SparseIndex
    ) -> bytes | None:
        """Encode the initial anchor for the given target sequence using the sparse index.

        Args:
            ascii_seq: The normalized ASCII target sequence.
            sparse_index: The sparse index containing the reference sequence.

        Returns:
            The encoded initial anchor as bytes, or None if no suitable anchor is found.
        """
        ascii_ref_seq = sparse_index.ascii_ref_seq
        ref_seq_length = len(ascii_ref_seq)
        if (
            len(ascii_seq) < JdnaSeqCodec._GLOBAL_SEED
            or len(ascii_seq) > ref_seq_length
            or len(ascii_seq) > JdnaSeqCodec._BLOCK_SIZE
            or ascii_seq[: JdnaSeqCodec._SEED] == ascii_ref_seq[: JdnaSeqCodec._SEED]
            or ascii_seq[1 : JdnaSeqCodec._SEED + 1]
            == ascii_ref_seq[1 : JdnaSeqCodec._SEED + 1]
        ):
            return None

        # Rank sparse-index votes, then verify each complete candidate.
        votes = JdnaSeqCodec._initial_anchor_votes(ascii_seq, sparse_index)
        candidates = sorted(
            votes,
            key=lambda item: (
                -votes[item],
                abs(item[1] - int(item[0])),
                item[0],
                item[1],
            ),
        )[: JdnaSeqCodec._GLOBAL_CANDIDATES]
        literal_cost = (
            1 + len(JdnaSeqCodec._varint(len(ascii_seq))) + (len(ascii_seq) + 1) // 2
        )
        for reverse, start in candidates:
            if reverse:
                ref_pos = start - len(ascii_seq)
                if ref_pos < 0 or start > ref_seq_length:
                    continue
                if (
                    ascii_ref_seq[ref_pos:start].translate(JdnaSeqCodec._COMPLEMENT)[
                        ::-1
                    ]
                    != ascii_seq
                ):
                    continue
                records = bytearray()
                JdnaSeqCodec._write_copy(
                    records, 0, ref_pos, len(ascii_seq), reverse=True
                )
                return bytes(records) if len(records) < literal_cost else None
            # A circular match may need two copies, one on each side of the origin.
            first_length = min(len(ascii_seq), ref_seq_length - start)
            if ascii_seq[:first_length] != ascii_ref_seq[start : start + first_length]:
                continue
            if (
                ascii_seq[first_length:]
                != ascii_ref_seq[: len(ascii_seq) - first_length]
            ):
                continue
            records = bytearray((0,))
            records.extend(JdnaSeqCodec._varint(2 * start))
            records.extend(JdnaSeqCodec._varint(first_length))
            if first_length < len(ascii_seq):
                records.append(0)
                records.extend(JdnaSeqCodec._varint(2 * (start + first_length) - 1))
                records.extend(JdnaSeqCodec._varint(len(ascii_seq) - first_length))
            return bytes(records) if len(records) < literal_cost else None
        return None

    class _Matcher:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
        """Keep target-specific matching state for bounded seed searches."""

        # pylint: disable=protected-access

        def __init__(self, ascii_seq: bytes, ascii_ref_seq: bytes) -> None:
            self.ascii_seq = ascii_seq
            self.ascii_ref_seq = ascii_ref_seq
            self._local_miss_ref_cursor: int | None = None
            self._local_miss_start = 0
            self._local_miss_end = 0
            self._index_ref_cursor: int | None = None
            self._index: dict[bytes, int] = {}
            self._ref_end = 0
            self._index_end = 0

        def find_seed(
            self, cursor: int, ref_cursor: int, end: int
        ) -> tuple[int, int, bool] | None:
            """Find the first baseline match without considering truncated seeds.

            Args:
                cursor: Start of the target scan.
                ref_cursor: Current reference position.
                end: Exclusive target block boundary.

            Returns:
                Target and reference positions and whether the hit is a
                single-base substitution, or None if no seed matches.
            """
            ascii_seq = self.ascii_seq
            ascii_ref_seq = self.ascii_ref_seq

            # Try aligned seeds first, including one base after a possible SNP.
            if (
                cursor + JdnaSeqCodec._SEED <= end
                and ref_cursor + JdnaSeqCodec._SEED <= len(ascii_ref_seq)
                and ascii_seq[cursor : cursor + JdnaSeqCodec._SEED]
                == ascii_ref_seq[ref_cursor : ref_cursor + JdnaSeqCodec._SEED]
            ):
                return cursor, ref_cursor, False
            if (
                cursor + 1 + JdnaSeqCodec._SEED <= end
                and ref_cursor + 1 + JdnaSeqCodec._SEED <= len(ascii_ref_seq)
                and ascii_seq[cursor + 1 : cursor + 1 + JdnaSeqCodec._SEED]
                == ascii_ref_seq[ref_cursor + 1 : ref_cursor + 1 + JdnaSeqCodec._SEED]
            ):
                return cursor + 1, ref_cursor + 1, True
            # Rebuild the local reference index only when its cursor changes.
            if self._index_ref_cursor != ref_cursor:
                self._index_ref_cursor = ref_cursor
                self._ref_end = min(
                    ref_cursor + JdnaSeqCodec._LOCAL_WINDOW, len(ascii_ref_seq)
                )
                self._index_end = min(
                    ref_cursor + JdnaSeqCodec._INDEX_WINDOW, len(ascii_ref_seq)
                )
                self._index.clear()
                for ref_pos in range(
                    ref_cursor,
                    max(self._ref_end, self._index_end) - JdnaSeqCodec._SEED + 1,
                ):
                    self._index.setdefault(
                        ascii_ref_seq[ref_pos : ref_pos + JdnaSeqCodec._SEED], ref_pos
                    )
            search_end = max(
                cursor,
                min(cursor + JdnaSeqCodec._LOCAL_WINDOW, end) - JdnaSeqCodec._SEED + 1,
            )
            # Do not rescan target positions that already missed at this reference cursor.
            if (
                self._local_miss_ref_cursor == ref_cursor
                and self._local_miss_start <= cursor <= self._local_miss_end
            ):
                search_start = min(self._local_miss_end, search_end)
            else:
                self._local_miss_ref_cursor = ref_cursor
                self._local_miss_start = cursor
                self._local_miss_end = cursor
                search_start = cursor
            for target_pos in range(search_start, search_end):
                match_pos = self._index.get(
                    ascii_seq[target_pos : target_pos + JdnaSeqCodec._SEED]
                )
                if (
                    match_pos is not None
                    and match_pos + JdnaSeqCodec._SEED <= self._ref_end
                ):
                    return target_pos, match_pos, False
            self._local_miss_end = max(self._local_miss_end, search_end)
            # Also check the current target seed against the wider reference index.
            if (
                cursor + JdnaSeqCodec._SEED <= end
                and ref_cursor + JdnaSeqCodec._SEED <= len(ascii_ref_seq)
            ):
                indexed_pos = self._index.get(
                    ascii_seq[cursor : cursor + JdnaSeqCodec._SEED]
                )
                if (
                    indexed_pos is not None
                    and indexed_pos + JdnaSeqCodec._SEED <= self._index_end
                ):
                    return cursor, indexed_pos, False
            return None

    @staticmethod
    def _encode_records(  # pylint: disable=too-many-locals,too-many-branches,too-many-statements
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        sparse_index: JdnaSeqCodec._SparseIndex | None = None,
    ) -> bytes:
        """Encode baseline ODI records, retaining reference position across blocks.

        Args:
            ascii_seq: Normalized target sequence.
            ascii_ref_seq: Normalized reference sequence.
            sparse_index: Optional reference index shared across targets.

        Returns:
            Packed match and literal records before gzip compression.
        """
        records = bytearray()
        cursor = 0
        ref_cursor = 0
        matcher = JdnaSeqCodec._Matcher(ascii_seq, ascii_ref_seq)
        sparse_index = (
            sparse_index
            if sparse_index is not None
            else JdnaSeqCodec._SparseIndex(ascii_ref_seq)
        )
        # Try a complete circular or reverse anchor before scanning records.
        initial_hit = None
        if (
            len(ascii_seq) >= JdnaSeqCodec._SEED
            and ascii_seq[: JdnaSeqCodec._SEED] != ascii_ref_seq[: JdnaSeqCodec._SEED]
            and ascii_seq[1 : JdnaSeqCodec._SEED + 1]
            != ascii_ref_seq[1 : JdnaSeqCodec._SEED + 1]
        ):
            initial_hit = matcher.find_seed(
                0, 0, min(len(ascii_seq), JdnaSeqCodec._BLOCK_SIZE)
            )
        circular = (
            JdnaSeqCodec._encode_initial_anchor(ascii_seq, sparse_index)
            if initial_hit is None or initial_hit[0] != initial_hit[1]
            else None
        )
        if circular is not None:
            return circular
        failures = 0
        next_global_probe = 0
        reverse_cursor: int | None = None
        # cursor scans the target; pending marks the first not-yet-emitted base.
        while cursor < len(ascii_seq):
            end = min(cursor + JdnaSeqCodec._BLOCK_SIZE, len(ascii_seq))
            pending = cursor
            while cursor < end:
                # Continue an established reverse-complement match when possible.
                if (
                    reverse_cursor is not None
                    and reverse_cursor + 1 >= JdnaSeqCodec._GLOBAL_SEED
                ):
                    reverse_seed = reverse_cursor + 1 - JdnaSeqCodec._GLOBAL_SEED
                    if (
                        cursor + JdnaSeqCodec._GLOBAL_SEED <= end
                        and ascii_seq[cursor : cursor + JdnaSeqCodec._GLOBAL_SEED]
                        == ascii_ref_seq[reverse_seed : reverse_cursor + 1].translate(
                            JdnaSeqCodec._COMPLEMENT
                        )[::-1]
                    ):
                        length = JdnaSeqCodec._extend_reverse_match(
                            ascii_seq,
                            ascii_ref_seq,
                            cursor,
                            reverse_seed,
                            end,
                        )
                        ref_pos = reverse_cursor + 1 - length
                        ref_cursor, pending = JdnaSeqCodec._emit_match(
                            records,
                            ascii_seq,
                            pending,
                            cursor,
                            ref_cursor,
                            ref_pos,
                            length,
                            reverse=True,
                        )
                        reverse_cursor = ref_pos - 1
                        cursor += length
                        failures = 0
                        next_global_probe = 0
                        continue
                # Compare an N-run record with retaining the same bases as literals.
                if (
                    ascii_seq[cursor] == ord("n")
                    and reverse_cursor is None
                    and not (
                        cursor + JdnaSeqCodec._SEED <= end
                        and ref_cursor + JdnaSeqCodec._SEED <= len(ascii_ref_seq)
                        and ascii_seq[cursor : cursor + JdnaSeqCodec._SEED]
                        == ascii_ref_seq[ref_cursor : ref_cursor + JdnaSeqCodec._SEED]
                    )
                ):
                    run_end = cursor + 1
                    while run_end < end and ascii_seq[run_end] == ord("n"):
                        run_end += 1
                    run_length = run_end - cursor
                    if JdnaSeqCodec._literal_cost(run_end - pending) <= (
                        JdnaSeqCodec._literal_cost(cursor - pending)
                        + 2
                        + JdnaSeqCodec._integer_cost(run_length)
                    ):
                        cursor = run_end
                        continue
                    JdnaSeqCodec._literal(records, ascii_seq[pending:cursor])
                    records.append(3)
                    records.extend(JdnaSeqCodec._varint(run_length))
                    records.append(JdnaSeqCodec._CODES[ord("n")])
                    pending = cursor = run_end
                    failures = 0
                    next_global_probe = 0
                    continue
                # Fall back to local matches and bounded global relocation.
                hit = matcher.find_seed(cursor, ref_cursor, end)
                if hit is None or (reverse_cursor is not None and hit[2]):
                    failures += 1
                    # Probe globally after four local misses, or immediately at the start.
                    if (cursor == 0 or failures >= 4) and cursor >= next_global_probe:
                        relocation, next_global_probe = sparse_index.find(
                            ascii_seq, cursor, ref_cursor, end
                        )
                        reverse = False
                        # Attempt to find a global relocation for the current cursor position.
                        if relocation is None:
                            relocation = sparse_index.find_reverse(
                                ascii_seq, cursor, ref_cursor, end
                            )
                            reverse = relocation is not None
                        # If no relocation is found, continue probing locally until the next global probe.
                        if relocation is not None:
                            target_pos, ref_pos, length = relocation
                            ref_cursor, pending = JdnaSeqCodec._emit_match(
                                records,
                                ascii_seq,
                                pending,
                                target_pos,
                                ref_cursor,
                                ref_pos,
                                length,
                                reverse=reverse,
                            )
                            reverse_cursor = ref_pos - 1 if reverse else None
                            cursor = target_pos + length
                            failures = 0
                            next_global_probe = 0
                            continue
                    cursor += 1
                    if reverse_cursor is not None:
                        reverse_cursor -= 1
                    continue
                # Extend a local forward seed and emit it only when cost-effective.
                failures = 0
                next_global_probe = 0
                reverse_cursor = None
                target_pos, ref_pos, snp = hit
                length = JdnaSeqCodec._extend_match(
                    ascii_seq,
                    ascii_ref_seq,
                    target_pos,
                    ref_pos,
                    end,
                    JdnaSeqCodec._SEED,
                )
                ref_cursor, pending = JdnaSeqCodec._emit_match(
                    records,
                    ascii_seq,
                    pending,
                    target_pos,
                    ref_cursor,
                    ref_pos,
                    length,
                    reverse=False,
                    snp=snp,
                )
                cursor = target_pos + length
            # Flush any unmatched target suffix before moving to the next block.
            JdnaSeqCodec._literal(records, ascii_seq[pending:end])
        return bytes(records)

    class _RecordReader:
        """Read one bounded GZIP member without inflating the complete stream."""

        # pylint: disable=protected-access

        def __init__(self, payload: bytes, decoded_length: int) -> None:
            self.payload = payload
            self.decompressor = zlib.decompressobj(wbits=31)
            self.position = 0
            self.buffer = bytearray()
            self.produced = 0
            self.decoded_length = decoded_length
            # A record costs at most one opcode and two 10-byte integers per base.
            self.maximum = 21 * decoded_length

        def _fill(self) -> None:
            """Inflate a bounded chunk into the record buffer.

            Raises:
                ValueError: If the gzip stream is invalid, truncated or too large.
            """
            if self.decompressor.unconsumed_tail:
                data = self.decompressor.unconsumed_tail
            else:
                data = self.payload[
                    self.position : self.position + JdnaSeqCodec._CHUNK_SIZE
                ]
                self.position += len(data)
            if not data:
                raise ValueError("Truncated GZIP payload")
            try:
                chunk = self.decompressor.decompress(
                    data,
                    min(JdnaSeqCodec._CHUNK_SIZE, self.maximum - self.produced + 1),
                )
            except zlib.error as error:
                raise ValueError("Invalid GZIP payload") from error
            self.produced += len(chunk)
            if self.produced > self.maximum:
                raise ValueError("Record stream exceeds decoded length bound")
            self.buffer.extend(chunk)
            if self.decompressor.eof and (
                self.decompressor.unused_data or self.position != len(self.payload)
            ):
                raise ValueError("Trailing GZIP payload data")

        def read(self, length: int, allow_eof: bool = False) -> bytes:
            """Read a complete record field, or an optional byte at member EOF.

            Raises:
                ValueError: If the GZIP stream or a record field is incomplete.
            """
            while len(self.buffer) < length and not self.decompressor.eof:
                self._fill()
            if len(self.buffer) < length:
                if allow_eof and not self.buffer:
                    return b""
                raise ValueError("Truncated record")
            result = bytes(self.buffer[:length])
            del self.buffer[:length]
            return result

        def integer(self) -> int:
            """Read a canonical unsigned 64-bit LEB128 integer.

            Raises:
                ValueError: If the integer is truncated, overlong or out of range.
            """
            value = 0
            for index in range(10):
                byte = self.read(1)[0]
                if index == 9 and byte > 1:
                    raise ValueError("Record integer exceeds 64 bits")
                value |= (byte & 127) << (7 * index)
                if not byte & 128:
                    if index and byte == 0:
                        raise ValueError("Overlong record integer")
                    return value
            raise ValueError("Record integer exceeds 64 bits")

    @staticmethod
    def _decode_copy(
        reader: JdnaSeqCodec._RecordReader,
        ascii_ref_seq: bytes,
        output: bytearray,
        ref_cursor: int,
        *,
        reverse: bool,
    ) -> int:
        """Decode a copy operation from the reference sequence.

        Raises:
            ValueError: If the copy length is invalid or outside the reference.
        """
        # Decode the copy operation by first reading the encoded delta and length from the record reader.
        encoded_delta = reader.integer()
        delta = (
            encoded_delta // 2 if encoded_delta % 2 == 0 else -(encoded_delta // 2) - 1
        )
        length = reader.integer()
        # Calculate the absolute position in the reference sequence based on the delta and the current reference cursor.
        position = ref_cursor + delta
        if not length or length > reader.decoded_length - len(output):
            raise ValueError("Invalid copy length")
        if position < 0 or position + length > len(ascii_ref_seq):
            raise ValueError("Copy outside reference")
        copied = ascii_ref_seq[position : position + length]
        output.extend(
            copied.translate(JdnaSeqCodec._COMPLEMENT)[::-1] if reverse else copied
        )
        return position + length

    @staticmethod
    def _decode_text(
        reader: JdnaSeqCodec._RecordReader,
        output: bytearray,
        remaining: int,
        is_run: bool,
    ) -> None:
        """Decode a text operation from the payload.

        Raises:
            ValueError: If the text length is invalid or contains invalid symbols.
        """
        length = reader.integer()
        if not length or length > remaining:
            raise ValueError("Invalid record length")
        if is_run:
            symbol = reader.read(1)[0]
            if symbol >= len(JdnaSeqCodec._DECODE_CODES):
                raise ValueError("Invalid run symbol")
            output.extend(bytes((JdnaSeqCodec._DECODE_CODES[symbol],)) * length)
            return
        # Unpack two nucleotide codes per byte and validate odd-length padding.
        packed_length = (length + 1) // 2
        for offset in range(0, packed_length, JdnaSeqCodec._CHUNK_SIZE // 2):
            packed = reader.read(
                min(JdnaSeqCodec._CHUNK_SIZE // 2, packed_length - offset)
            )
            symbols = binascii.hexlify(packed).translate(JdnaSeqCodec._HEX_LITERAL)
            if length % 2 and offset + len(packed) == packed_length:
                if packed[-1] & 15:
                    raise ValueError("Invalid literal padding")
                symbols = symbols[:-1]
            output.extend(symbols)

    @staticmethod
    def _decode_records(
        payload: bytes, ascii_ref_seq: bytes, decoded_length: int
    ) -> bytes:
        """Decode a sequence of records from the payload.

        Raises:
            ValueError: If any record is invalid or the decoded length does not match.
        """
        reader = JdnaSeqCodec._RecordReader(payload, decoded_length)
        output = bytearray()
        ref_cursor = 0
        while opcode_bytes := reader.read(1, allow_eof=True):
            opcode = opcode_bytes[0]
            remaining = decoded_length - len(output)
            # Opcodes select forward/reverse copy, substitution, literal or run.
            if opcode in (0, 4):
                ref_cursor = JdnaSeqCodec._decode_copy(
                    reader, ascii_ref_seq, output, ref_cursor, reverse=opcode == 4
                )
            elif opcode == 1:
                symbol = reader.read(1)[0]
                if symbol >= len(JdnaSeqCodec._DECODE_CODES) or ref_cursor >= len(
                    ascii_ref_seq
                ):
                    raise ValueError("Invalid SNP record")
                if not remaining:
                    raise ValueError("SNP exceeds decoded length")
                output.append(JdnaSeqCodec._DECODE_CODES[symbol])
                ref_cursor += 1
            elif opcode in (2, 3):
                JdnaSeqCodec._decode_text(reader, output, remaining, opcode == 3)
            else:
                raise ValueError("Unknown record opcode")
        if len(output) != decoded_length:
            raise ValueError("Decoded length does not match frame")
        return bytes(output)

    @staticmethod
    def _unpack_frame(
        frame: bytes, limit: int | None
    ) -> tuple[int, bytes, bytes, bytes]:
        """Unpack a JDNA frame into its components.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is truncated, has an invalid header, length, or checksum.
        """
        if not isinstance(frame, bytes):
            raise TypeError("Sequence frames must be bytes")
        JdnaSeqCodec._check_limit(limit)
        if len(frame) < JdnaSeqCodec._HEADER.size + JdnaSeqCodec._CHECKSUM_SIZE:
            raise ValueError("Truncated JDNA frame")
        # Validate the frame header and checksum before exposing its metadata.
        magic, version, mode, length, payload_length, digest, ref_digest = (
            JdnaSeqCodec._HEADER.unpack_from(frame)
        )
        if (
            magic != JdnaSeqCodec.CODEC_ID.value.to_bytes(4, "big")
            or version != 1
            or mode != 1
        ):
            raise ValueError("Unsupported JDNA frame")
        if (
            len(frame)
            != JdnaSeqCodec._HEADER.size + payload_length + JdnaSeqCodec._CHECKSUM_SIZE
        ):
            raise ValueError("Invalid JDNA frame length")
        if (
            hashlib.sha256(frame[: -JdnaSeqCodec._CHECKSUM_SIZE]).digest()
            != frame[-JdnaSeqCodec._CHECKSUM_SIZE :]
        ):
            raise ValueError("Invalid JDNA frame checksum")
        if limit is not None and length > limit:
            raise ValueError("Decoded length exceeds limit")
        return (
            length,
            digest,
            ref_digest,
            frame[JdnaSeqCodec._HEADER.size : -JdnaSeqCodec._CHECKSUM_SIZE],
        )

    @classmethod
    def _encode_many(
        cls,
        seqs: list[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> list[bytes]:
        """Encode independent frames against one required reference.

        Args:
            seqs: Target sequences in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            filter_gaps: Remove target gaps before encoding.

        Returns:
            One JDNA frame per target.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If the reference is absent or symbols are invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if ref_seq is None:
            raise ValueError("A reference is required")
        # Reuse the normalized reference and its sparse index across the batch.
        ascii_ref_seq = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(ascii_ref_seq).digest()
        sparse_index = JdnaSeqCodec._SparseIndex(ascii_ref_seq)
        frames = []
        for sequence in seqs:
            ascii_seq = JdnaSeqCodec._normalize(sequence, filter_gaps)
            # Compute the digest of the normalized target sequence for inclusion in the header.
            payload = gzip.compress(
                JdnaSeqCodec._encode_records(ascii_seq, ascii_ref_seq, sparse_index),
                compresslevel=6,
                mtime=0,
            )
            header = JdnaSeqCodec._HEADER.pack(
                cls.CODEC_ID.value.to_bytes(4, "big"),
                1,
                1,
                len(ascii_seq),
                len(payload),
                hashlib.sha256(ascii_seq).digest(),
                ref_digest,
            )
            content = header + payload
            frames.append(content + hashlib.sha256(content).digest())
        return frames

    @classmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode frames with the exact reference used during encoding.

        Args:
            seqs: Independent frames in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            max_decoded_length: Optional maximum decoded size per frame.

        Returns:
            Normalized sequences.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If a limit, reference, frame or decoded content is invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        JdnaSeqCodec._check_limit(max_decoded_length)
        if ref_seq is None:
            raise ValueError("A reference is required")
        ascii_ref_seq = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(ascii_ref_seq).digest()
        result = []
        for frame in seqs:
            length, digest, expected_ref, payload = JdnaSeqCodec._unpack_frame(
                frame, max_decoded_length
            )
            if ref_digest != expected_ref:
                raise ValueError("Reference digest does not match frame")
            decoded = JdnaSeqCodec._decode_records(payload, ascii_ref_seq, length)
            if hashlib.sha256(decoded).digest() != digest:
                raise ValueError("Decoded sequence digest does not match frame")
            result.append(decoded.decode("ascii"))
        return result

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Inspect checked frame metadata without decoding its payload.

        Args:
            encoded_seq: JDNA frame to inspect.

        Returns:
            Unverified sequence and reference identities and declared length.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is invalid.
        """
        length, digest, ref_digest, _ = JdnaSeqCodec._unpack_frame(encoded_seq, None)
        return SeqInfo(
            codec_id=cls.CODEC_ID,
            codec_version=1,
            encoded_size=len(encoded_seq),
            decoded_size=length,
            shape=(length,),
            is_lossless=True,
            seq_hash=digest[:16],
            checksum=encoded_seq[-JdnaSeqCodec._CHECKSUM_SIZE :],
            dependencies=(ref_digest[:16],),
            block_count=1,
            has_index=False,
            ref_based=True,
            ref_seq_hash=ref_digest[:16],
        )

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect declared frame metadata without decoding the sequence.

        Args:
            encoded_seq: Complete JDNA frame.
            decode: Accepted for interface consistency; metadata is in the frame.

        Returns:
            Unverified metadata declared by the structurally checked frame.

        Raises:
            TypeError: If the frame or decode flag has an invalid type.
            ValueError: If the frame is malformed.
        """
        if not isinstance(decode, bool):
            raise TypeError("decode must be a boolean")
        return JdnaSeqCodec.get_seq_info(encoded_seq)

    @classmethod
    def get_ref_seq_id(cls, encoded_seq: bytes) -> UUID | None:
        """Return the unverified reference identity declared by a checked frame.

        Args:
            encoded_seq: JDNA frame to inspect.

        Returns:
            The reference identity.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is invalid.
        """
        return cls.get_seq_info(encoded_seq).ref_seq_id
