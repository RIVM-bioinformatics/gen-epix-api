"""Stateful encoder for JDNA match, substitution, and literal records."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gen_epix.biocodec.seq.jdna.matcher import Matcher
from gen_epix.biocodec.seq.jdna.sparse_index import SparseIndex

if TYPE_CHECKING:
    from gen_epix.biocodec.seq.jdna.jdna_seq_codec import JdnaSeqCodec


class RecordEncoder:  # pylint: disable=too-many-instance-attributes,too-few-public-methods
    """Hold matching state while encoding a target sequence's records."""

    # pylint: disable=protected-access

    def __init__(
        self,
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        sparse_index: SparseIndex | None,
        *,
        codec: type[JdnaSeqCodec],
    ) -> None:
        """Initialize record encoding state for a target sequence.

        Args:
            ascii_seq: Normalized target sequence bytes.
            ascii_ref_seq: Normalized reference sequence bytes.
            sparse_index: Optional reference index shared with other targets.
            codec: Codec class that provides record encoding operations.
        """
        self.codec = codec
        self.ascii_seq = ascii_seq
        self.ascii_ref_seq = ascii_ref_seq
        self.records = bytearray()
        self.cursor = 0
        self.pending = 0
        self.ref_cursor = 0
        self.matcher = Matcher(ascii_seq, ascii_ref_seq, codec=codec)
        self.sparse_index = (
            sparse_index
            if sparse_index is not None
            else SparseIndex(ascii_ref_seq, codec=codec)
        )
        self.failures = 0
        self.next_global_probe = 0
        self.reverse_cursor: int | None = None

    def encode(self) -> bytes:
        """Try an initial anchor, then encode each bounded target block."""
        initial_anchor = self._try_initial_anchor()
        if initial_anchor is not None:
            return initial_anchor
        while self.cursor < len(self.ascii_seq):
            end = min(self.cursor + self.codec._BLOCK_SIZE, len(self.ascii_seq))
            self._encode_block(end)
        return bytes(self.records)

    def _try_initial_anchor(self) -> bytes | None:
        """Try a complete circular or reverse anchor before scanning records."""
        initial_hit = None
        if (
            len(self.ascii_seq) >= self.codec._SEED
            and self.ascii_seq[: self.codec._SEED]
            != self.ascii_ref_seq[: self.codec._SEED]
            and self.ascii_seq[1 : self.codec._SEED + 1]
            != self.ascii_ref_seq[1 : self.codec._SEED + 1]
        ):
            initial_hit = self.matcher.find_seed(
                0, 0, min(len(self.ascii_seq), self.codec._BLOCK_SIZE)
            )
        if initial_hit is not None and initial_hit[0] == initial_hit[1]:
            return None
        return self.codec._encode_initial_anchor(self.ascii_seq, self.sparse_index)

    def _encode_block(self, end: int) -> None:
        self.pending = self.cursor
        # cursor scans the target; pending marks the first not-yet-emitted base.
        while self.cursor < end:
            if self._continue_reverse_match(end):
                continue
            if self._encode_n_run(end):
                continue
            self._match_or_skip(end)
        # Flush any unmatched target suffix before moving to the next block.
        self.codec._literal(self.records, self.ascii_seq[self.pending : end])

    def _continue_reverse_match(self, end: int) -> bool:
        """Continue an established reverse-complement match when possible."""
        reverse_cursor = self.reverse_cursor
        if reverse_cursor is None or reverse_cursor + 1 < self.codec._GLOBAL_SEED:
            return False
        reverse_seed = reverse_cursor + 1 - self.codec._GLOBAL_SEED
        if (
            self.cursor + self.codec._GLOBAL_SEED > end
            or self.ascii_seq[self.cursor : self.cursor + self.codec._GLOBAL_SEED]
            != self.ascii_ref_seq[reverse_seed : reverse_cursor + 1].translate(
                self.codec._COMPLEMENT
            )[::-1]
        ):
            return False
        length = self.codec._extend_reverse_match(
            self.ascii_seq,
            self.ascii_ref_seq,
            self.cursor,
            reverse_seed,
            end,
        )
        ref_pos = reverse_cursor + 1 - length
        self.ref_cursor, self.pending = self.codec._emit_match(
            self.records,
            self.ascii_seq,
            self.pending,
            self.cursor,
            self.ref_cursor,
            ref_pos,
            length,
            reverse=True,
        )
        self.reverse_cursor = ref_pos - 1
        self.cursor += length
        self.failures = 0
        self.next_global_probe = 0
        return True

    def _encode_n_run(self, end: int) -> bool:
        """Encode an N-run when its record is cheaper than literal bases."""
        if (
            self.ascii_seq[self.cursor] != ord("n")
            or self.reverse_cursor is not None
            or self._has_aligned_seed(end)
        ):
            return False
        # Compare an N-run record with retaining the same bases as literals.
        run_end = self.cursor + 1
        while run_end < end and self.ascii_seq[run_end] == ord("n"):
            run_end += 1
        run_length = run_end - self.cursor
        if self.codec._literal_cost(run_end - self.pending) <= (
            self.codec._literal_cost(self.cursor - self.pending)
            + 2
            + self.codec._integer_cost(run_length)
        ):
            self.cursor = run_end
            return True
        self.codec._literal(self.records, self.ascii_seq[self.pending : self.cursor])
        self.records.append(3)
        self.records.extend(self.codec._varint(run_length))
        self.records.append(self.codec._CODES[ord("n")])
        self.pending = run_end
        self.cursor = run_end
        self.failures = 0
        self.next_global_probe = 0
        return True

    def _has_aligned_seed(self, end: int) -> bool:
        """Check for the exact current seed used by N-run eligibility."""
        return (
            self.cursor + self.codec._SEED <= end
            and self.ref_cursor + self.codec._SEED <= len(self.ascii_ref_seq)
            and self.ascii_seq[self.cursor : self.cursor + self.codec._SEED]
            == self.ascii_ref_seq[self.ref_cursor : self.ref_cursor + self.codec._SEED]
        )

    def _match_or_skip(self, end: int) -> None:
        """Use a local match or advance toward a bounded global probe."""
        hit = self.matcher.find_seed(self.cursor, self.ref_cursor, end)
        if hit is None or (self.reverse_cursor is not None and hit[2]):
            # Fall back to local matches and bounded global relocation.
            self._record_local_miss(end)
            return
        self._encode_local_match(hit, end)

    def _record_local_miss(self, end: int) -> None:
        """Probe for a relocation after repeated local misses."""
        self.failures += 1
        # Probe globally after four local misses, or immediately at the start.
        if (self.cursor == 0 or self.failures >= 4) and (
            self.cursor >= self.next_global_probe
        ):
            relocation = self._find_global_relocation(end)
            if relocation is not None:
                target_pos, ref_pos, length, reverse = relocation
                self.ref_cursor, self.pending = self.codec._emit_match(
                    self.records,
                    self.ascii_seq,
                    self.pending,
                    target_pos,
                    self.ref_cursor,
                    ref_pos,
                    length,
                    reverse=reverse,
                )
                self.reverse_cursor = ref_pos - 1 if reverse else None
                self.cursor = target_pos + length
                self.failures = 0
                self.next_global_probe = 0
                return
        # If no relocation is found, continue probing locally until the next global probe.
        self.cursor += 1
        if self.reverse_cursor is not None:
            self.reverse_cursor -= 1

    def _find_global_relocation(self, end: int) -> tuple[int, int, int, bool] | None:
        """Attempt to find a forward or reverse global relocation."""
        relocation, self.next_global_probe = self.sparse_index.find(
            self.ascii_seq, self.cursor, self.ref_cursor, end
        )
        reverse = False
        # Attempt to find a global relocation for the current cursor position.
        if relocation is None:
            relocation = self.sparse_index.find_reverse(
                self.ascii_seq, self.cursor, self.ref_cursor, end
            )
            reverse = relocation is not None
        if relocation is None:
            return None
        target_pos, ref_pos, length = relocation
        return target_pos, ref_pos, length, reverse

    def _encode_local_match(self, hit: tuple[int, int, bool], end: int) -> None:
        """Extend a local forward seed and emit it only when cost-effective."""
        self.failures = 0
        self.next_global_probe = 0
        self.reverse_cursor = None
        target_pos, ref_pos, snp = hit
        length = self.codec._extend_match(
            self.ascii_seq,
            self.ascii_ref_seq,
            target_pos,
            ref_pos,
            end,
            self.codec._SEED,
        )
        self.ref_cursor, self.pending = self.codec._emit_match(
            self.records,
            self.ascii_seq,
            self.pending,
            target_pos,
            self.ref_cursor,
            ref_pos,
            length,
            reverse=False,
            snp=snp,
        )
        self.cursor = target_pos + length
