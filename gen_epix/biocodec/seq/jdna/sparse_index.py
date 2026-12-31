"""Sparse reference-index support for JDNA matching."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gen_epix.biocodec.seq.jdna.jdna_seq_codec import JdnaSeqCodec


class SparseIndex:
    """Build and reuse a bounded-occurrence reference index on demand."""

    # pylint: disable=protected-access

    def __init__(self, ascii_ref_seq: bytes, *, codec: type[JdnaSeqCodec]) -> None:
        """Initialize an index for a normalized reference.

        Args:
            ascii_ref_seq: Normalized reference sequence bytes.
            codec: Codec class that provides the JDNA matching operations.
        """
        self.codec = codec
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
                len(self.ascii_ref_seq) - self.codec._GLOBAL_SEED + 1,
                self.codec._GLOBAL_STRIDE,
            ):
                key = self.ascii_ref_seq[position : position + self.codec._GLOBAL_SEED]
                occurrences = self.positions.setdefault(key, [])
                if len(occurrences) < self.codec._GLOBAL_CANDIDATES:
                    occurrences.append(position)
        return self.positions

    def get_canonical_positions(self) -> dict[bytes, list[tuple[int, bool]]]:
        """Return the lazily built orientation-aware reference index."""
        if self.canonical_positions is None:
            self.canonical_positions = {}
            for position in range(
                0,
                len(self.ascii_ref_seq) - self.codec._GLOBAL_SEED + 1,
                self.codec._GLOBAL_STRIDE,
            ):
                forward = self.ascii_ref_seq[
                    position : position + self.codec._GLOBAL_SEED
                ]
                # Reverse-complement matching cannot distinguish u from t.
                if b"u" in forward:
                    continue
                reverse = forward.translate(self.codec._COMPLEMENT)[::-1]
                # A shared canonical key groups both orientations of a seed.
                key = min(forward, reverse)
                occurrences = self.canonical_positions.setdefault(key, [])
                if len(occurrences) < self.codec._GLOBAL_CANDIDATES:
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
            cursor + self.codec._GLOBAL_LOOKAHEAD,
            end - self.codec._GLOBAL_SEED + 1,
        )
        if cursor >= search_end or len(self.ascii_ref_seq) < self.codec._GLOBAL_SEED:
            return None, max(cursor + 1, search_end)
        # Select the best nearby anchor before extending candidate matches.
        index = self.get_positions()
        anchor_pos, anchor_positions = self._find_forward_anchor(
            ascii_seq, cursor, ref_cursor, search_end, index
        )
        if not anchor_positions:
            return None, search_end
        best = self._best_forward_match(
            ascii_seq,
            cursor,
            ref_cursor,
            end,
            (anchor_pos, anchor_positions),
        )
        assert best is not None
        return best[1], anchor_pos + 1

    def _find_forward_anchor(
        self,
        ascii_seq: bytes,
        cursor: int,
        ref_cursor: int,
        search_end: int,
        index: dict[bytes, list[int]],
    ) -> tuple[int, list[int]]:
        """Select a non-repetitive forward seed near the reference cursor."""
        anchor_pos = cursor
        anchor_rank: tuple[int, int, int] | None = None
        anchor_positions: list[int] = []
        for target_pos in range(cursor, search_end):
            positions = index.get(
                ascii_seq[target_pos : target_pos + self.codec._GLOBAL_SEED]
            )
            if not positions:
                continue
            for ref_pos in positions:
                distance = abs(ref_pos - ref_cursor)
                # Prefer nearby, less repetitive anchors, then earlier targets.
                neighborhood = sum(
                    distance > limit for limit in self.codec._GLOBAL_NEIGHBORHOODS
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
        return anchor_pos, anchor_positions

    def _best_forward_match(
        self,
        ascii_seq: bytes,
        cursor: int,
        ref_cursor: int,
        end: int,
        anchor: tuple[int, list[int]],
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
        """Choose the longest verified forward match for an anchor."""
        # Rank verified matches by length, expected displacement and position.
        best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        anchor_pos, anchor_positions = anchor
        for ref_pos in anchor_positions:
            length = self.codec._extend_match(
                ascii_seq,
                self.ascii_ref_seq,
                anchor_pos,
                ref_pos,
                end,
                self.codec._GLOBAL_SEED,
            )
            rank = (
                -length,
                abs(ref_pos - ref_cursor - (anchor_pos - cursor)),
                ref_pos,
            )
            if best is None or rank < best[0]:
                best = rank, (anchor_pos, ref_pos, length)
        return best

    def find_reverse(  # pylint: disable=too-many-locals
        self, ascii_seq: bytes, cursor: int, ref_cursor: int, end: int
    ) -> tuple[int, int, int] | None:
        """Find a bounded, symbol-verified reverse-complement anchor."""
        search_end = min(
            cursor + self.codec._GLOBAL_LOOKAHEAD,
            end - self.codec._GLOBAL_SEED + 1,
        )
        if cursor >= search_end or len(self.ascii_ref_seq) < self.codec._GLOBAL_SEED:
            return None
        # Locate candidate reverse-complement seeds before extending them.
        anchor = self._find_reverse_anchor(ascii_seq, cursor, search_end)
        if anchor is None:
            return None
        anchor_pos, anchor_positions = anchor
        best = self._best_reverse_match(
            ascii_seq, ref_cursor, end, anchor_pos, anchor_positions
        )
        assert best is not None
        return best[1]

    def _find_reverse_anchor(
        self, ascii_seq: bytes, cursor: int, search_end: int
    ) -> tuple[int, list[int]] | None:
        """Find the target seed with the fewest verified reverse candidates."""
        index = self.get_canonical_positions()
        anchor_pos = cursor
        anchor_positions: list[int] | None = None
        for target_pos in range(cursor, search_end):
            seed = ascii_seq[target_pos : target_pos + self.codec._GLOBAL_SEED]
            if b"u" in seed:
                continue
            reverse = seed.translate(self.codec._COMPLEMENT)[::-1]
            key = min(seed, reverse)
            candidates = index.get(key)
            if candidates is None:
                continue
            # A canonical-key hit still needs an exact reverse-strand check.
            positions = [
                position
                for position, _ in candidates
                if self.ascii_ref_seq[
                    position : position + self.codec._GLOBAL_SEED
                ].translate(self.codec._COMPLEMENT)[::-1]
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
        return anchor_pos, anchor_positions

    def _best_reverse_match(
        self,
        ascii_seq: bytes,
        ref_cursor: int,
        end: int,
        anchor_pos: int,
        anchor_positions: list[int],
    ) -> tuple[tuple[int, int, int], tuple[int, int, int]] | None:
        """Choose the longest verified reverse match for an anchor."""
        # Evaluate each candidate anchor position and select the best one based on extension length and proximity to the reference cursor.
        best: tuple[tuple[int, int, int], tuple[int, int, int]] | None = None
        for position in anchor_positions:
            length = self.codec._extend_reverse_match(
                ascii_seq, self.ascii_ref_seq, anchor_pos, position, end
            )
            ref_pos = position + self.codec._GLOBAL_SEED - length
            rank = (-length, abs(ref_pos - ref_cursor), ref_pos)
            if best is None or rank < best[0]:
                best = rank, (anchor_pos, ref_pos, length)
        return best
