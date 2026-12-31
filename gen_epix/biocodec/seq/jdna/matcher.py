"""Local match-search support for JDNA record encoding."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from gen_epix.biocodec.seq.jdna.jdna_seq_codec import JdnaSeqCodec


class Matcher:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
    """Keep target-specific matching state for bounded seed searches."""

    # pylint: disable=protected-access

    def __init__(
        self, ascii_seq: bytes, ascii_ref_seq: bytes, *, codec: type[JdnaSeqCodec]
    ) -> None:
        """Initialize target-specific state for local match searches.

        Args:
            ascii_seq: Normalized target sequence bytes.
            ascii_ref_seq: Normalized reference sequence bytes.
            codec: Codec class that provides JDNA matching constants.
        """
        self.codec = codec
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
        # Try aligned seeds first, including one base after a possible SNP.
        aligned_seed = self._find_aligned_seed(cursor, ref_cursor, end)
        if aligned_seed is not None:
            return aligned_seed

        self._rebuild_reference_index(ref_cursor)
        return self._find_indexed_seed(cursor, ref_cursor, end)

    def _find_aligned_seed(
        self, cursor: int, ref_cursor: int, end: int
    ) -> tuple[int, int, bool] | None:
        """Check aligned and single-substitution seeds without an index."""
        if (
            cursor + self.codec._SEED <= end
            and ref_cursor + self.codec._SEED <= len(self.ascii_ref_seq)
            and self.ascii_seq[cursor : cursor + self.codec._SEED]
            == self.ascii_ref_seq[ref_cursor : ref_cursor + self.codec._SEED]
        ):
            return cursor, ref_cursor, False
        if (
            cursor + 1 + self.codec._SEED <= end
            and ref_cursor + 1 + self.codec._SEED <= len(self.ascii_ref_seq)
            and self.ascii_seq[cursor + 1 : cursor + 1 + self.codec._SEED]
            == self.ascii_ref_seq[ref_cursor + 1 : ref_cursor + 1 + self.codec._SEED]
        ):
            return cursor + 1, ref_cursor + 1, True
        return None

    def _rebuild_reference_index(self, ref_cursor: int) -> None:
        """Rebuild the local reference index only when its cursor changes."""
        if self._index_ref_cursor != ref_cursor:
            self._index_ref_cursor = ref_cursor
            self._ref_end = min(
                ref_cursor + self.codec._LOCAL_WINDOW, len(self.ascii_ref_seq)
            )
            self._index_end = min(
                ref_cursor + self.codec._INDEX_WINDOW, len(self.ascii_ref_seq)
            )
            self._index.clear()
            for ref_pos in range(
                ref_cursor,
                max(self._ref_end, self._index_end) - self.codec._SEED + 1,
            ):
                self._index.setdefault(
                    self.ascii_ref_seq[ref_pos : ref_pos + self.codec._SEED],
                    ref_pos,
                )

    def _find_indexed_seed(
        self, cursor: int, ref_cursor: int, end: int
    ) -> tuple[int, int, bool] | None:
        """Search the cached local index and the wider current-seed index."""
        ascii_seq = self.ascii_seq
        ascii_ref_seq = self.ascii_ref_seq
        search_end = max(
            cursor,
            min(cursor + self.codec._LOCAL_WINDOW, end) - self.codec._SEED + 1,
        )
        search_start = self._local_search_start(cursor, ref_cursor, search_end)
        match = self._find_local_indexed_seed(ascii_seq, search_start, search_end)
        if match is not None:
            return match
        self._local_miss_end = max(self._local_miss_end, search_end)
        # Also check the current target seed against the wider reference index.
        return self._find_current_indexed_seed(
            ascii_seq, ascii_ref_seq, cursor, ref_cursor, end
        )

    def _local_search_start(self, cursor: int, ref_cursor: int, search_end: int) -> int:
        """Skip target positions already scanned at the same reference cursor."""
        # Do not rescan target positions that already missed at this reference cursor.
        if (
            self._local_miss_ref_cursor == ref_cursor
            and self._local_miss_start <= cursor <= self._local_miss_end
        ):
            return min(self._local_miss_end, search_end)
        self._local_miss_ref_cursor = ref_cursor
        self._local_miss_start = cursor
        self._local_miss_end = cursor
        return cursor

    def _find_local_indexed_seed(
        self, ascii_seq: bytes, search_start: int, search_end: int
    ) -> tuple[int, int, bool] | None:
        """Return the first local match whose seed fits the local window."""
        for target_pos in range(search_start, search_end):
            match_pos = self._index.get(
                ascii_seq[target_pos : target_pos + self.codec._SEED]
            )
            if match_pos is not None and match_pos + self.codec._SEED <= self._ref_end:
                return target_pos, match_pos, False
        return None

    def _find_current_indexed_seed(
        self,
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        cursor: int,
        ref_cursor: int,
        end: int,
    ) -> tuple[int, int, bool] | None:
        """Check the current target seed against the wider reference index."""
        if cursor + self.codec._SEED <= end and ref_cursor + self.codec._SEED <= len(
            ascii_ref_seq
        ):
            indexed_pos = self._index.get(ascii_seq[cursor : cursor + self.codec._SEED])
            if (
                indexed_pos is not None
                and indexed_pos + self.codec._SEED <= self._index_end
            ):
                return cursor, indexed_pos, False
        return None
