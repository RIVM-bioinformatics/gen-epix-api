"""Verify optional sequence metadata and compatibility identities."""

from dataclasses import FrozenInstanceError
from uuid import UUID

import pytest

from gen_epix.biocodec import SeqInfo


def test_unknown_metadata_remains_distinct_from_empty_sequence() -> None:
    """Test unknown metadata remains distinct from empty sequence."""
    unknown = SeqInfo()
    empty = SeqInfo(decoded_size=0, ref_based=False, dependencies=())
    assert unknown.length is None
    assert unknown.seq_hash is None
    assert unknown.ref_seq_id is None
    assert empty.length == 0
    assert empty.dependencies == ()
    assert empty.ref_based is False
    with pytest.raises(FrozenInstanceError):
        empty.decoded_size = 1  # type: ignore[misc]


def test_compatibility_ids_are_unmodified_uuid_bytes() -> None:
    """Test compatibility ids are unmodified UUID bytes."""
    target = bytes.fromhex("48752e49fec8b5ae25860bf7c4f4a0f0")
    reference = bytes.fromhex("e3b0c44298fc1c149afbf4c8996fb924")
    info = SeqInfo(seq_hash=target, ref_based=True, ref_seq_hash=reference)
    assert info.seq_hash == target
    assert info.seq_id == UUID(bytes=target)
    assert info.ref_seq_id == UUID(bytes=reference)
