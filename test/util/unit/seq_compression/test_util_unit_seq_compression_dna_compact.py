import hashlib

import pytest

from gen_epix.util.seq_compression import DnaCompactSeqCompressor

EMPTY_FRAME = bytes.fromhex(
    "444e4143010000000000000000000000000000000000"
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "2e37a919676b3c3ca7775eb8d3f135c449dbb9b376e423ca2dd014af427c317c"
)


@pytest.mark.parametrize("reference", [None, b"", b"acgt"])
def test_frame_round_trip_preserves_payload_and_sequence_identity(reference):
    frame = DnaCompactSeqCompressor._pack_frame(b"acgtnu", b"compressed", reference)

    decoded = DnaCompactSeqCompressor._unpack_frame(frame, 6, reference)

    assert decoded.decoded_length == 6
    assert decoded.decoded_digest == hashlib.sha256(b"acgtnu").digest()
    assert decoded.payload == b"compressed"


def test_empty_frame_matches_format_golden_vector():
    assert DnaCompactSeqCompressor._pack_frame(b"", b"", None) == EMPTY_FRAME
    assert DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, 0, None).payload == b""


@pytest.mark.parametrize("limit", [-1, True, 1.5, None])
def test_invalid_length_limit_is_rejected(limit):
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, limit, None)


def test_decoded_length_limit_is_enforced():
    frame = DnaCompactSeqCompressor._pack_frame(b"ac", b"x", None)
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCompressor._unpack_frame(frame, 1, None)
    assert DnaCompactSeqCompressor._unpack_frame(frame, 2, None).decoded_length == 2


@pytest.mark.parametrize("frame", [b"", EMPTY_FRAME[:20], EMPTY_FRAME[:-1]])
def test_truncated_frame_is_rejected(frame):
    with pytest.raises(ValueError):
        DnaCompactSeqCompressor._unpack_frame(frame, 0, None)


@pytest.mark.parametrize("offset,value", [(0, 0), (4, 2), (5, 2)])
def test_unsupported_header_is_rejected(offset, value):
    frame = bytearray(EMPTY_FRAME)
    frame[offset] = value
    with pytest.raises(ValueError, match="Unsupported"):
        DnaCompactSeqCompressor._unpack_frame(bytes(frame), 0, None)


def test_extra_bytes_and_corrupt_payload_are_rejected():
    frame = DnaCompactSeqCompressor._pack_frame(b"a", b"x", None)
    with pytest.raises(ValueError, match="length"):
        DnaCompactSeqCompressor._unpack_frame(frame + b"x", 1, None)
    corrupted = bytearray(frame)
    corrupted[-33] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCompressor._unpack_frame(bytes(corrupted), 1, None)


@pytest.mark.parametrize("reference", [None, b"different"])
def test_missing_or_wrong_reference_is_rejected(reference):
    frame = DnaCompactSeqCompressor._pack_frame(b"a", b"x", b"reference")
    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCompressor._unpack_frame(frame, 1, reference)


def test_reference_is_rejected_for_reference_free_frame():
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, 0, b"")


def test_nonzero_reference_digest_in_reference_free_frame_is_rejected():
    frame = bytearray(EMPTY_FRAME)
    frame[54] = 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCompressor._unpack_frame(bytes(frame), 0, None)
