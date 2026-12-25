"""Verify gzip sequence encoding and validation."""

import gzip
import hashlib
from uuid import UUID

import pytest

from gen_epix.biocodec import GzipSeqCodec


def test_round_trip_and_metadata() -> None:
    sequences = ["ACGTURYSWKMBDHVN", "", "a-c"]
    frames = GzipSeqCodec.encode(sequences, filter_gaps=True)
    assert GzipSeqCodec.decode(frames) == ["acgturyswkmbdhvn", "", "ac"]
    assert frames == GzipSeqCodec.encode(sequences, filter_gaps=True)
    info = GzipSeqCodec.get_seq_info(frames[0])
    assert info.length == 16
    assert info.seq_hash == UUID(
        bytes=hashlib.sha256(b"acgturyswkmbdhvn").digest()[:16]
    )
    assert info.ref_seq_id is None
    assert gzip.decompress(frames[2]) == b"ac"


def test_legacy_info_is_lazy_and_can_compute_canonical_content() -> None:
    frame = gzip.compress(b"A-CGT", mtime=0)
    lazy = GzipSeqCodec.get_info(frame)
    assert lazy.decoded_size is None
    assert lazy.content_hash is None
    decoded = GzipSeqCodec.get_info(frame, decode=True)
    assert decoded.decoded_size == 4
    assert decoded.content_hash == hashlib.sha256(b"acgt").digest()[:16]
    assert decoded.ref_based is False


def test_legacy_info_rejects_truncated_optional_header() -> None:
    frame = bytearray(gzip.compress(b"acgt", mtime=0))
    frame[3] |= 4
    with pytest.raises(ValueError, match="extra field"):
        GzipSeqCodec.get_info(bytes(frame))


def test_decode_accepts_external_gzip_and_filters_gaps() -> None:
    frame = gzip.compress(b"A-C") + gzip.compress(b"GT-U")
    assert GzipSeqCodec.decode([frame], max_decoded_length=5) == ["acgtu"]
    with pytest.raises(ValueError, match="exceeds"):
        GzipSeqCodec.decode([frame], max_decoded_length=4)
    assert GzipSeqCodec.decode([gzip.compress(b"---")], max_decoded_length=0) == [""]


def test_normalize_preserves_canonical_gzip_and_rewrites_other_content() -> None:
    canonical = gzip.compress(b"acgt", compresslevel=1, mtime=0)
    assert GzipSeqCodec.normalize_frame(canonical) == ("acgt", canonical)
    sequence, frame = GzipSeqCodec.normalize_frame(gzip.compress(b"A-CGT"))
    assert sequence == "acgt"
    assert gzip.decompress(frame) == b"acgt"
    with pytest.raises(ValueError, match="non-negative"):
        GzipSeqCodec.normalize_frame(canonical, -1)


@pytest.mark.parametrize(
    "filename,mtime", [("", 123), ("sample.fa", 0), ("sample.fa", 123)]
)
def test_normalize_clears_filename_and_timestamp(filename: str, mtime: int) -> None:
    import io

    buffer = io.BytesIO()
    with gzip.GzipFile(
        filename=filename, mode="wb", fileobj=buffer, mtime=mtime
    ) as stream:
        stream.write(b"acgt")
    frame = gzip.compress(b"a", mtime=0) + buffer.getvalue()
    sequence, normalized = GzipSeqCodec.normalize_frame(frame)
    assert sequence == "aacgt"
    assert normalized[:2] == b"\x1f\x8b"
    assert normalized[3] & 8 == 0
    assert normalized[4:8] == bytes(4)
    assert gzip.decompress(normalized) == b"aacgt"
    assert GzipSeqCodec.normalize_frame(normalized) == (sequence, normalized)


def test_normalize_accepts_padding_between_canonical_members() -> None:
    frame = gzip.compress(b"a", mtime=0) + b"\0\0" + gzip.compress(b"c", mtime=0)
    assert GzipSeqCodec.normalize_frame(frame) == ("ac", frame)


@pytest.mark.parametrize("sequence", ["A-C", "ACX", "é"])
def test_encode_rejects_non_iupac_input(sequence: str) -> None:
    with pytest.raises(ValueError):
        GzipSeqCodec.encode([sequence])


@pytest.mark.parametrize(
    "frame", [b"", b"\0", b"invalid", b"\x1f\x8b", gzip.compress(b"ACX")]
)
def test_decode_rejects_invalid_frames(frame: bytes) -> None:
    with pytest.raises(ValueError):
        GzipSeqCodec.decode([frame])


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_decode_rejects_invalid_limits(limit: object) -> None:
    with pytest.raises(ValueError, match="non-negative"):
        GzipSeqCodec.decode([], max_decoded_length=limit)  # type: ignore[arg-type]


def test_rejects_invalid_types_and_references() -> None:
    with pytest.raises(TypeError):
        GzipSeqCodec.encode("AC")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.encode([None])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        GzipSeqCodec.encode([], filter_gaps=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.decode("AC")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.decode(["AC"])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="reference"):
        GzipSeqCodec.encode([], ref_seq="")
    with pytest.raises(ValueError, match="reference"):
        GzipSeqCodec.decode([], ref_seq="")
