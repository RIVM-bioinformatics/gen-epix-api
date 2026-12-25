"""Provide an independent reference-based JDNA sequence codec."""

from __future__ import annotations

import binascii
import gzip
import hashlib
import struct
import zlib
from uuid import UUID

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import CodecId
from gen_epix.biocodec.seq.seq_info import SeqInfo


class JdnaSeqCodec(SeqCodec):
    """Encapsulate independently framed, reference-based nucleotide compression.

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

    _SYMBOLS = b"acgturyswkmbdhvn"
    _CODES = {symbol: index for index, symbol in enumerate(_SYMBOLS)}
    _LITERAL_HEX = bytes.maketrans(_SYMBOLS, b"0123456789abcdef")
    _HEX_LITERAL = bytes.maketrans(b"0123456789abcdef", _SYMBOLS)
    _COMPLEMENT = bytes.maketrans(_SYMBOLS, b"tgcaayrswmkvhdbn")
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
    def _normalize(sequence: str, filter_gaps: bool = False) -> bytes:
        if not isinstance(sequence, str):
            raise TypeError("Sequences must be strings")
        try:
            normalized = sequence.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Sequence contains invalid IUPAC symbols") from error
        if filter_gaps:
            normalized = normalized.replace(b"-", b"")
        if normalized.translate(None, JdnaSeqCodec._SYMBOLS):
            raise ValueError("Sequence contains invalid IUPAC symbols")
        return normalized

    @staticmethod
    def _check_limit(limit: int | None) -> None:
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or limit < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")

    @staticmethod
    def _varint(value: int) -> bytes:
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

    @staticmethod
    def _copy_cost(ref_cursor: int, ref_pos: int, length: int) -> int:
        delta = ref_pos - ref_cursor
        encoded_delta = 2 * delta if delta >= 0 else -2 * delta - 1
        return (
            1
            + JdnaSeqCodec._integer_cost(encoded_delta)
            + JdnaSeqCodec._integer_cost(length)
        )

    @staticmethod
    def _literal(output: bytearray, sequence: bytes) -> None:
        if not sequence:
            return
        output.append(2)
        output.extend(JdnaSeqCodec._varint(len(sequence)))
        for index in range(0, len(sequence), JdnaSeqCodec._CHUNK_SIZE):
            hexadecimal = sequence[index : index + JdnaSeqCodec._CHUNK_SIZE].translate(
                JdnaSeqCodec._LITERAL_HEX
            )
            if len(hexadecimal) % 2:
                hexadecimal += b"0"
            output.extend(binascii.unhexlify(hexadecimal))

    @staticmethod
    def _extend_match(
        target: bytes,
        reference: bytes,
        target_pos: int,
        ref_pos: int,
        end: int,
        seed: int,
    ) -> int:
        length = seed
        max_length = min(end - target_pos, len(reference) - ref_pos)
        while (
            length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length
            and target[
                target_pos + length : target_pos
                + length
                + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
            == reference[
                ref_pos + length : ref_pos + length + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
        ):
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        while (
            length < max_length
            and target[target_pos + length] == reference[ref_pos + length]
        ):
            length += 1
        return length

    @staticmethod
    def _extend_reverse_match(
        target: bytes, reference: bytes, target_pos: int, ref_pos: int, end: int
    ) -> int:
        length = JdnaSeqCodec._GLOBAL_SEED
        max_length = min(end - target_pos, ref_pos + JdnaSeqCodec._GLOBAL_SEED)
        while length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length:
            ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length
            if (
                target[
                    target_pos + length : target_pos
                    + length
                    + JdnaSeqCodec._MATCH_CHUNK_SIZE
                ]
                != reference[
                    ref_end - JdnaSeqCodec._MATCH_CHUNK_SIZE : ref_end
                ].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            ):
                break
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        while length < max_length:
            ref_pos_next = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length - 1
            if (
                target[target_pos + length]
                != JdnaSeqCodec._COMPLEMENT[reference[ref_pos_next]]
            ):
                break
            length += 1
        return length

    @staticmethod
    def _write_copy(
        records: bytearray, ref_cursor: int, ref_pos: int, length: int, *, reverse: bool
    ) -> int:
        delta = ref_pos - ref_cursor
        records.append(4 if reverse else 0)
        records.extend(
            JdnaSeqCodec._varint(2 * delta if delta >= 0 else -2 * delta - 1)
        )
        records.extend(JdnaSeqCodec._varint(length))
        return ref_pos + length

    @staticmethod
    def _emit_match(
        records: bytearray,
        target: bytes,
        pending: int,
        target_pos: int,
        ref_cursor: int,
        ref_pos: int,
        length: int,
        *,
        reverse: bool,
        snp: bool = False,
    ) -> tuple[int, int]:
        prefix_length = target_pos - pending
        if prefix_length == 0 and ref_pos == ref_cursor:
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor, ref_pos, length, reverse=reverse
                ),
                target_pos + length,
            )
        if snp and prefix_length == 1 and ref_pos == ref_cursor + 1 and length >= 5:
            records.extend((1, JdnaSeqCodec._CODES[target[pending]]))
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor + 1, ref_pos, length, reverse=False
                ),
                target_pos + length,
            )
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
        if literal_cost < copy_cost:
            return ref_cursor, pending
        if use_snp:
            JdnaSeqCodec._literal(records, target[pending : target_pos - 1])
            records.extend((1, JdnaSeqCodec._CODES[target[target_pos - 1]]))
            ref_cursor += 1
        else:
            JdnaSeqCodec._literal(records, target[pending:target_pos])
        ref_cursor = JdnaSeqCodec._write_copy(
            records, ref_cursor, ref_pos, length, reverse=reverse
        )
        return ref_cursor, target_pos + length

    class _SparseIndex:
        """Build and reuse a bounded-occurrence reference index on demand."""

        # pylint: disable=protected-access

        def __init__(self, reference: bytes) -> None:
            self.reference = reference
            self.positions: dict[bytes, list[int]] | None = None
            self.canonical_positions: dict[bytes, list[tuple[int, bool]]] | None = None

        def get_positions(self) -> dict[bytes, list[int]]:
            """Return the lazily built forward reference index."""
            if self.positions is None:
                self.positions = {}
                for position in range(
                    0,
                    len(self.reference) - JdnaSeqCodec._GLOBAL_SEED + 1,
                    JdnaSeqCodec._GLOBAL_STRIDE,
                ):
                    key = self.reference[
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
                    len(self.reference) - JdnaSeqCodec._GLOBAL_SEED + 1,
                    JdnaSeqCodec._GLOBAL_STRIDE,
                ):
                    forward = self.reference[
                        position : position + JdnaSeqCodec._GLOBAL_SEED
                    ]
                    if b"u" in forward:
                        continue
                    reverse = forward.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                    key = min(forward, reverse)
                    occurrences = self.canonical_positions.setdefault(key, [])
                    if len(occurrences) < JdnaSeqCodec._GLOBAL_CANDIDATES:
                        occurrences.append((position, forward == key))
            return self.canonical_positions

        def find(
            self, target: bytes, cursor: int, ref_cursor: int, end: int
        ) -> tuple[tuple[int, int, int] | None, int]:
            """Find a verified relocation within a bounded consecutive target scan."""
            search_end = min(
                cursor + JdnaSeqCodec._GLOBAL_LOOKAHEAD,
                end - JdnaSeqCodec._GLOBAL_SEED + 1,
            )
            if cursor >= search_end or len(self.reference) < JdnaSeqCodec._GLOBAL_SEED:
                return None, max(cursor + 1, search_end)
            index = self.get_positions()
            anchor_pos = cursor
            anchor_rank: tuple[int, int, int] | None = None
            anchor_positions: list[int] = []
            for target_pos in range(cursor, search_end):
                key = target[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
                positions = index.get(key)
                if not positions:
                    continue
                for ref_pos in positions:
                    distance = abs(ref_pos - ref_cursor)
                    neighborhood = sum(
                        distance > limit for limit in JdnaSeqCodec._GLOBAL_NEIGHBORHOODS
                    )
                    rank = (neighborhood, len(positions), target_pos)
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
            best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
            for ref_pos in anchor_positions:
                length = JdnaSeqCodec._extend_match(
                    target,
                    self.reference,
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

        def find_reverse(
            self, target: bytes, cursor: int, ref_cursor: int, end: int
        ) -> tuple[int, int, int] | None:
            """Find a bounded, symbol-verified reverse-complement anchor."""
            search_end = min(
                cursor + JdnaSeqCodec._GLOBAL_LOOKAHEAD,
                end - JdnaSeqCodec._GLOBAL_SEED + 1,
            )
            if cursor >= search_end or len(self.reference) < JdnaSeqCodec._GLOBAL_SEED:
                return None
            index = self.get_canonical_positions()
            anchor_pos = cursor
            anchor_positions: list[int] | None = None
            for target_pos in range(cursor, search_end):
                seed = target[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
                if b"u" in seed:
                    continue
                reverse = seed.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                key = min(seed, reverse)
                candidates = index.get(key)
                if candidates is None:
                    continue
                positions = [
                    position
                    for position, _ in candidates
                    if self.reference[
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
            best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
            for position in anchor_positions:
                length = JdnaSeqCodec._extend_reverse_match(
                    target, self.reference, anchor_pos, position, end
                )
                ref_pos = position + JdnaSeqCodec._GLOBAL_SEED - length
                rank = (-length, abs(ref_pos - ref_cursor), ref_pos)
                if best is None or rank < best[0]:
                    best = rank, (anchor_pos, ref_pos, length)
            assert best is not None
            return best[1]

    @staticmethod
    def _initial_anchor_votes(
        target: bytes, sparse_index: JdnaSeqCodec._SparseIndex
    ) -> dict[tuple[bool, int], int]:
        reference = sparse_index.reference
        reference_length = len(reference)
        forward_index = sparse_index.get_positions()
        canonical_index = sparse_index.get_canonical_positions()
        last_seed = len(target) - JdnaSeqCodec._GLOBAL_SEED
        target_positions: set[int] = set()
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
        votes: dict[tuple[bool, int], int] = {}
        for target_pos in sorted(target_positions):
            seed = target[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
            for ref_pos in forward_index.get(seed) or ():
                start = (ref_pos - target_pos) % reference_length
                key = False, start
                votes[key] = votes.get(key, 0) + 1
            if b"u" in seed:
                continue
            reverse = seed.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            for ref_pos, _ in canonical_index.get(min(seed, reverse)) or ():
                if reference[ref_pos : ref_pos + JdnaSeqCodec._GLOBAL_SEED] != reverse:
                    continue
                ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED + target_pos
                key = True, ref_end
                votes[key] = votes.get(key, 0) + 1
        return votes

    @staticmethod
    def _encode_initial_anchor(
        target: bytes, sparse_index: JdnaSeqCodec._SparseIndex
    ) -> bytes | None:
        reference = sparse_index.reference
        reference_length = len(reference)
        if (
            len(target) < JdnaSeqCodec._GLOBAL_SEED
            or len(target) > reference_length
            or len(target) > JdnaSeqCodec._BLOCK_SIZE
            or target[: JdnaSeqCodec._SEED] == reference[: JdnaSeqCodec._SEED]
            or target[1 : JdnaSeqCodec._SEED + 1]
            == reference[1 : JdnaSeqCodec._SEED + 1]
        ):
            return None

        votes = JdnaSeqCodec._initial_anchor_votes(target, sparse_index)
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
            1 + len(JdnaSeqCodec._varint(len(target))) + (len(target) + 1) // 2
        )
        for reverse, start in candidates:
            if reverse:
                ref_pos = start - len(target)
                if ref_pos < 0 or start > reference_length:
                    continue
                if (
                    reference[ref_pos:start].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
                    != target
                ):
                    continue
                records = bytearray()
                JdnaSeqCodec._write_copy(records, 0, ref_pos, len(target), reverse=True)
                return bytes(records) if len(records) < literal_cost else None
            first_length = min(len(target), reference_length - start)
            if target[:first_length] != reference[start : start + first_length]:
                continue
            if target[first_length:] != reference[: len(target) - first_length]:
                continue
            records = bytearray((0,))
            records.extend(JdnaSeqCodec._varint(2 * start))
            records.extend(JdnaSeqCodec._varint(first_length))
            if first_length < len(target):
                records.append(0)
                records.extend(JdnaSeqCodec._varint(2 * (start + first_length) - 1))
                records.extend(JdnaSeqCodec._varint(len(target) - first_length))
            return bytes(records) if len(records) < literal_cost else None
        return None

    class _Matcher:
        """Keep target-specific matching state for bounded seed searches."""

        # pylint: disable=protected-access

        def __init__(self, target: bytes, reference: bytes) -> None:
            self.target = target
            self.reference = reference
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
            """Find the first baseline match without considering truncated seeds."""
            target = self.target
            reference = self.reference

            if (
                cursor + JdnaSeqCodec._SEED <= end
                and ref_cursor + JdnaSeqCodec._SEED <= len(reference)
                and target[cursor : cursor + JdnaSeqCodec._SEED]
                == reference[ref_cursor : ref_cursor + JdnaSeqCodec._SEED]
            ):
                return cursor, ref_cursor, False
            if (
                cursor + 1 + JdnaSeqCodec._SEED <= end
                and ref_cursor + 1 + JdnaSeqCodec._SEED <= len(reference)
                and target[cursor + 1 : cursor + 1 + JdnaSeqCodec._SEED]
                == reference[ref_cursor + 1 : ref_cursor + 1 + JdnaSeqCodec._SEED]
            ):
                return cursor + 1, ref_cursor + 1, True
            if self._index_ref_cursor != ref_cursor:
                self._index_ref_cursor = ref_cursor
                self._ref_end = min(
                    ref_cursor + JdnaSeqCodec._LOCAL_WINDOW, len(reference)
                )
                self._index_end = min(
                    ref_cursor + JdnaSeqCodec._INDEX_WINDOW, len(reference)
                )
                self._index.clear()
                for ref_pos in range(
                    ref_cursor,
                    max(self._ref_end, self._index_end) - JdnaSeqCodec._SEED + 1,
                ):
                    self._index.setdefault(
                        reference[ref_pos : ref_pos + JdnaSeqCodec._SEED], ref_pos
                    )
            search_end = max(
                cursor,
                min(cursor + JdnaSeqCodec._LOCAL_WINDOW, end) - JdnaSeqCodec._SEED + 1,
            )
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
                    target[target_pos : target_pos + JdnaSeqCodec._SEED]
                )
                if (
                    match_pos is not None
                    and match_pos + JdnaSeqCodec._SEED <= self._ref_end
                ):
                    return target_pos, match_pos, False
            self._local_miss_end = max(self._local_miss_end, search_end)
            if (
                cursor + JdnaSeqCodec._SEED <= end
                and ref_cursor + JdnaSeqCodec._SEED <= len(reference)
            ):
                indexed_pos = self._index.get(
                    target[cursor : cursor + JdnaSeqCodec._SEED]
                )
                if (
                    indexed_pos is not None
                    and indexed_pos + JdnaSeqCodec._SEED <= self._index_end
                ):
                    return cursor, indexed_pos, False
            return None

    @staticmethod
    def _encode_records(
        target: bytes,
        reference: bytes,
        sparse_index: JdnaSeqCodec._SparseIndex | None = None,
    ) -> bytes:
        """Encode baseline ODI records, retaining reference position across blocks."""
        records = bytearray()
        cursor = 0
        ref_cursor = 0
        matcher = JdnaSeqCodec._Matcher(target, reference)
        sparse_index = (
            sparse_index
            if sparse_index is not None
            else JdnaSeqCodec._SparseIndex(reference)
        )
        initial_hit = None
        if (
            len(target) >= JdnaSeqCodec._SEED
            and target[: JdnaSeqCodec._SEED] != reference[: JdnaSeqCodec._SEED]
            and target[1 : JdnaSeqCodec._SEED + 1]
            != reference[1 : JdnaSeqCodec._SEED + 1]
        ):
            initial_hit = matcher.find_seed(
                0, 0, min(len(target), JdnaSeqCodec._BLOCK_SIZE)
            )
        circular = (
            JdnaSeqCodec._encode_initial_anchor(target, sparse_index)
            if initial_hit is None or initial_hit[0] != initial_hit[1]
            else None
        )
        if circular is not None:
            return circular
        failures = 0
        next_global_probe = 0
        reverse_cursor: int | None = None
        while cursor < len(target):
            end = min(cursor + JdnaSeqCodec._BLOCK_SIZE, len(target))
            pending = cursor
            while cursor < end:
                if (
                    reverse_cursor is not None
                    and reverse_cursor + 1 >= JdnaSeqCodec._GLOBAL_SEED
                ):
                    reverse_seed = reverse_cursor + 1 - JdnaSeqCodec._GLOBAL_SEED
                    if (
                        cursor + JdnaSeqCodec._GLOBAL_SEED <= end
                        and target[cursor : cursor + JdnaSeqCodec._GLOBAL_SEED]
                        == reference[reverse_seed : reverse_cursor + 1].translate(
                            JdnaSeqCodec._COMPLEMENT
                        )[::-1]
                    ):
                        length = JdnaSeqCodec._extend_reverse_match(
                            target, reference, cursor, reverse_seed, end
                        )
                        ref_pos = reverse_cursor + 1 - length
                        ref_cursor, pending = JdnaSeqCodec._emit_match(
                            records,
                            target,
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
                if (
                    target[cursor] == ord("n")
                    and reverse_cursor is None
                    and not (
                        cursor + JdnaSeqCodec._SEED <= end
                        and ref_cursor + JdnaSeqCodec._SEED <= len(reference)
                        and target[cursor : cursor + JdnaSeqCodec._SEED]
                        == reference[ref_cursor : ref_cursor + JdnaSeqCodec._SEED]
                    )
                ):
                    run_end = cursor + 1
                    while run_end < end and target[run_end] == ord("n"):
                        run_end += 1
                    run_length = run_end - cursor
                    if JdnaSeqCodec._literal_cost(run_end - pending) <= (
                        JdnaSeqCodec._literal_cost(cursor - pending)
                        + 2
                        + JdnaSeqCodec._integer_cost(run_length)
                    ):
                        cursor = run_end
                        continue
                    JdnaSeqCodec._literal(records, target[pending:cursor])
                    records.append(3)
                    records.extend(JdnaSeqCodec._varint(run_length))
                    records.append(JdnaSeqCodec._CODES[ord("n")])
                    pending = cursor = run_end
                    failures = 0
                    next_global_probe = 0
                    continue
                hit = matcher.find_seed(cursor, ref_cursor, end)
                if hit is None or (reverse_cursor is not None and hit[2]):
                    failures += 1
                    if (cursor == 0 or failures >= 4) and cursor >= next_global_probe:
                        relocation, next_global_probe = sparse_index.find(
                            target, cursor, ref_cursor, end
                        )
                        reverse = False
                        if relocation is None:
                            relocation = sparse_index.find_reverse(
                                target, cursor, ref_cursor, end
                            )
                            reverse = relocation is not None
                        if relocation is not None:
                            target_pos, ref_pos, length = relocation
                            ref_cursor, pending = JdnaSeqCodec._emit_match(
                                records,
                                target,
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
                failures = 0
                next_global_probe = 0
                reverse_cursor = None
                target_pos, ref_pos, snp = hit
                length = JdnaSeqCodec._extend_match(
                    target, reference, target_pos, ref_pos, end, JdnaSeqCodec._SEED
                )
                ref_cursor, pending = JdnaSeqCodec._emit_match(
                    records,
                    target,
                    pending,
                    target_pos,
                    ref_cursor,
                    ref_pos,
                    length,
                    reverse=False,
                    snp=snp,
                )
                cursor = target_pos + length
            JdnaSeqCodec._literal(records, target[pending:end])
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
            self.maximum = 21 * decoded_length

        def _fill(self) -> None:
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
        reference: bytes,
        output: bytearray,
        ref_cursor: int,
        *,
        reverse: bool,
    ) -> int:
        encoded_delta = reader.integer()
        delta = (
            encoded_delta // 2 if encoded_delta % 2 == 0 else -(encoded_delta // 2) - 1
        )
        length = reader.integer()
        position = ref_cursor + delta
        if not length or length > reader.decoded_length - len(output):
            raise ValueError("Invalid copy length")
        if position < 0 or position + length > len(reference):
            raise ValueError("Copy outside reference")
        copied = reference[position : position + length]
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
        length = reader.integer()
        if not length or length > remaining:
            raise ValueError("Invalid record length")
        if is_run:
            symbol = reader.read(1)[0]
            if symbol >= len(JdnaSeqCodec._SYMBOLS):
                raise ValueError("Invalid run symbol")
            output.extend(bytes((JdnaSeqCodec._SYMBOLS[symbol],)) * length)
            return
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
    def _decode_records(payload: bytes, reference: bytes, decoded_length: int) -> bytes:
        reader = JdnaSeqCodec._RecordReader(payload, decoded_length)
        output = bytearray()
        ref_cursor = 0
        while opcode_bytes := reader.read(1, allow_eof=True):
            opcode = opcode_bytes[0]
            remaining = decoded_length - len(output)
            if opcode in (0, 4):
                ref_cursor = JdnaSeqCodec._decode_copy(
                    reader, reference, output, ref_cursor, reverse=opcode == 4
                )
            elif opcode == 1:
                symbol = reader.read(1)[0]
                if symbol >= len(JdnaSeqCodec._SYMBOLS) or ref_cursor >= len(reference):
                    raise ValueError("Invalid SNP record")
                if not remaining:
                    raise ValueError("SNP exceeds decoded length")
                output.append(JdnaSeqCodec._SYMBOLS[symbol])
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
        if not isinstance(frame, bytes):
            raise TypeError("Sequence frames must be bytes")
        JdnaSeqCodec._check_limit(limit)
        if len(frame) < JdnaSeqCodec._HEADER.size + JdnaSeqCodec._CHECKSUM_SIZE:
            raise ValueError("Truncated JDNA frame")
        magic, version, mode, length, payload_length, digest, ref_digest = (
            JdnaSeqCodec._HEADER.unpack_from(frame)
        )
        if magic != b"JDNA" or version != 1 or mode != 1:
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
    def encode(
        cls,
        sequences: list[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> list[bytes]:
        """Encode independent frames against one required reference.

        Args:
            sequences: Target sequences in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            filter_gaps: Remove target gaps before encoding.

        Returns:
            One JDNA frame per target.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If the reference is absent or symbols are invalid.
        """
        if not isinstance(sequences, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if ref_seq is None:
            raise ValueError("A reference is required")
        reference = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(reference).digest()
        sparse_index = JdnaSeqCodec._SparseIndex(reference)
        frames = []
        for sequence in sequences:
            target = JdnaSeqCodec._normalize(sequence, filter_gaps)
            payload = gzip.compress(
                JdnaSeqCodec._encode_records(target, reference, sparse_index),
                compresslevel=6,
                mtime=0,
            )
            header = JdnaSeqCodec._HEADER.pack(
                b"JDNA",
                1,
                1,
                len(target),
                len(payload),
                hashlib.sha256(target).digest(),
                ref_digest,
            )
            content = header + payload
            frames.append(content + hashlib.sha256(content).digest())
        return frames

    @classmethod
    def decode(
        cls,
        sequences: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode frames with the exact reference used during encoding.

        Args:
            sequences: Independent frames in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            max_decoded_length: Optional maximum decoded size per frame.

        Returns:
            Normalized sequences.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If a limit, reference, frame or decoded content is invalid.
        """
        if not isinstance(sequences, list):
            raise TypeError("Sequences must be a list")
        JdnaSeqCodec._check_limit(max_decoded_length)
        if ref_seq is None:
            raise ValueError("A reference is required")
        reference = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(reference).digest()
        result = []
        for frame in sequences:
            length, digest, expected_ref, payload = JdnaSeqCodec._unpack_frame(
                frame, max_decoded_length
            )
            if ref_digest != expected_ref:
                raise ValueError("Reference digest does not match frame")
            decoded = JdnaSeqCodec._decode_records(payload, reference, length)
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
            codec_id=CodecId.JDNA,
            codec_version=1,
            encoded_size=len(encoded_seq),
            decoded_size=length,
            shape=(length,),
            is_lossless=True,
            content_hash=digest[:16],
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
