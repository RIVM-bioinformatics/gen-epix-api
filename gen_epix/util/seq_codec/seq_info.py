"""Define metadata declared by encoded nucleotide sequences."""

from typing import NamedTuple
from uuid import UUID


class SeqInfo(NamedTuple):
    """Represents unverified sequence metadata declared by a checked encoding.

    Attributes:
        length: Declared decoded length in bytes.
        seq_hash: Declared UUID derived from the sequence digest.
        ref_seq_id: Declared UUID of the normalized reference sequence, or None.
    """

    length: int
    seq_hash: UUID
    ref_seq_id: UUID | None
