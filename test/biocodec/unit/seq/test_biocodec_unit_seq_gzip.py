"""Verify gzip sequence encoding and validation."""

import gzip
import hashlib
import io
from uuid import UUID

import pytest

from gen_epix.biocodec import ALPHABET_SYMBOLS_MAP, Alphabet, GzipSeqCodec


def test_round_trip_and_metadata() -> None:
    """Test round trip and metadata."""
    sequences = ["ACGTURYSWKMBDHVN", "", "a-c"]
    frames = GzipSeqCodec.encode_many(sequences, filter_gaps=True)
    assert frames[0][:2] == b"\x1f\x8b"
    assert GzipSeqCodec.decode_many(frames) == ["acgturyswkmbdhvn", "", "ac"]
    assert frames == GzipSeqCodec.encode_many(sequences, filter_gaps=True)
    info = GzipSeqCodec.get_seq_info(frames[0])
    assert info.length == 16
    assert info.seq_id == UUID(bytes=hashlib.sha256(b"acgturyswkmbdhvn").digest()[:16])
    assert info.ref_seq_id is None
    assert gzip.decompress(frames[2]) == b"ac"


def test_legacy_info_is_lazy_and_can_compute_canonical_content() -> None:
    """Test legacy info is lazy and can compute canonical content."""
    frame = gzip.compress(b"A-CGT", mtime=0)
    lazy = GzipSeqCodec.get_info(frame)
    assert lazy.decoded_size is None
    assert lazy.seq_hash is None
    decoded = GzipSeqCodec.get_info(frame, decode=True)
    assert decoded.decoded_size == 5
    assert decoded.seq_hash == hashlib.sha256(b"a-cgt").digest()[:16]
    assert decoded.ref_based is False


def test_legacy_info_rejects_truncated_optional_header() -> None:
    """Test legacy info rejects truncated optional header."""
    frame = bytearray(gzip.compress(b"acgt", mtime=0))
    frame[3] |= 4
    with pytest.raises(ValueError, match="extra field"):
        GzipSeqCodec.get_info(bytes(frame))


def test_decode_accepts_external_gzip_and_preserves_gaps() -> None:
    """Test decode accepts external gzip and preserves gaps."""
    frame = gzip.compress(b"A-C") + gzip.compress(b"GT-U")
    assert GzipSeqCodec.decode_many([frame], max_decoded_length=7) == ["a-cgt-u"]
    with pytest.raises(ValueError, match="exceeds"):
        GzipSeqCodec.decode_many([frame], max_decoded_length=6)
    assert GzipSeqCodec.decode_many([gzip.compress(b"---")], max_decoded_length=3) == [
        "---"
    ]


def test_normalize_preserves_canonical_gzip_and_rewrites_other_content() -> None:
    """Test normalize preserves canonical gzip and rewrites other content."""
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
    """Test normalize clears filename and timestamp."""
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
    """Test normalize accepts padding between canonical members."""
    frame = gzip.compress(b"a", mtime=0) + b"\0\0" + gzip.compress(b"c", mtime=0)
    assert GzipSeqCodec.normalize_frame(frame) == ("ac", frame)


@pytest.mark.parametrize("sequence", ["AC?", "é", "a c"])
def test_encode_rejects_invalid_sequence_input(sequence: str) -> None:
    """Test encode rejects invalid sequence input."""
    with pytest.raises(ValueError):
        GzipSeqCodec.encode_many([sequence])


@pytest.mark.parametrize(
    "frame",
    [
        b"",
        b"\0",
        b"invalid",
        b"\x1f\x8b",
        gzip.compress(b"AC?"),
        gzip.compress(b"\xff"),
    ],
)
def test_decode_rejects_invalid_frames(frame: bytes) -> None:
    """Test decode rejects invalid frames."""
    with pytest.raises(ValueError):
        GzipSeqCodec.decode_many([frame])


@pytest.mark.parametrize("alphabet", list(ALPHABET_SYMBOLS_MAP))
def test_all_supported_alphabets_round_trip(alphabet: Alphabet) -> None:
    """Test all supported alphabets round trip."""
    sequence = "".join(sorted(ALPHABET_SYMBOLS_MAP[alphabet]))
    frame = GzipSeqCodec.encode(sequence.upper())
    assert alphabet in GzipSeqCodec.get_spec().supported_alphabets
    assert GzipSeqCodec.decode(frame) == sequence
    assert gzip.decompress(frame) == sequence.encode("ascii")
    assert GzipSeqCodec.estimate_encoded_size(seq=sequence) > 0
    assert GzipSeqCodec.decode(GzipSeqCodec.encode(sequence, filter_gaps=True)) == (
        sequence.replace("-", "")
    )


def test_stream_preserves_gapped_protein_sequences() -> None:
    """Test stream preserves gapped protein sequences."""
    sequences = ["ACD-*", "UOX"]
    frames = GzipSeqCodec.encode_stream(iter(sequences))
    assert list(GzipSeqCodec.decode_stream(frames)) == ["acd-*", "uox"]


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_decode_rejects_invalid_limits(limit: object) -> None:
    """Test decode rejects invalid limits."""
    with pytest.raises(ValueError, match="non-negative"):
        GzipSeqCodec.decode_many([], max_decoded_length=limit)  # type: ignore[arg-type]


def test_rejects_invalid_types_and_references() -> None:
    """Test rejects invalid types and references."""
    with pytest.raises(TypeError):
        GzipSeqCodec.encode_many("AC")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.encode_many([None])  # type: ignore[list-item]
    with pytest.raises(TypeError):
        GzipSeqCodec.encode_many([], filter_gaps=1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.decode_many("AC")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        GzipSeqCodec.decode_many(["AC"])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="reference"):
        GzipSeqCodec.encode_many([], ref_seq="")
    with pytest.raises(ValueError, match="reference"):
        GzipSeqCodec.decode_many([], ref_seq="")
