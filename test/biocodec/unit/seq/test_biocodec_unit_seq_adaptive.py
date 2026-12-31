"""Test adaptive codec selection, encoding and decoding."""

import pytest

from gen_epix.biocodec import (
    AdaptiveSeqCodec,
    Alphabet,
    AsciiSeqCodec,
    DnaCompactSeqCodec,
    GzipSeqCodec,
    JdnaSeqCodec,
    SeqCodecId,
)


def test_adaptive_selects_smallest_applicable_frame() -> None:
    """Test adaptive selects smallest applicable frame."""
    reference = "acgt" * 100
    for seq in ("", "acg", "acgt" * 200, reference, "tu" * 200, "a-c*o"):
        frame = AdaptiveSeqCodec.encode(seq, reference)
        candidates = [AsciiSeqCodec.encode(seq), GzipSeqCodec.encode(seq)]
        if not set(seq) - set("acgturyswkmbdhvn"):
            candidates.append(JdnaSeqCodec.encode(seq, reference))
        assert len(frame) == min(map(len, candidates))
        assert AdaptiveSeqCodec.decode(frame, reference) == seq


def test_adaptive_decodes_existing_frames_and_rejects_unknown() -> None:
    """Test adaptive decodes existing frames and rejects unknown."""
    for codec, ref in (
        (AsciiSeqCodec, None),
        (GzipSeqCodec, None),
        (JdnaSeqCodec, "acgt"),
        (DnaCompactSeqCodec, "acgt"),
    ):
        frame = codec.encode("acgt", ref)
        assert AdaptiveSeqCodec.decode(frame, ref) == "acgt"
        assert (
            AdaptiveSeqCodec.get_info(frame).codec_id == codec.get_info(frame).codec_id
        )
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.decode(b"unknown")


def test_best_reference_selects_per_sequence_and_identifies_reference() -> None:
    """Test best reference selects per sequence and identifies reference."""
    refs = ["a" * 500, "c" * 500]
    seqs = ["a" * 500, "c" * 500]
    frames = AdaptiveSeqCodec.encode_many_with_best_reference(
        iter(seqs), iter(refs), Alphabet.DNA_ACGT, SeqCodecId.JDNA
    )
    for seq, frame in zip(seqs, frames):
        expected = [JdnaSeqCodec.encode(seq, ref) for ref in refs]
        assert len(frame) == min(map(len, expected))
        ref_hash = AdaptiveSeqCodec.get_info(frame).ref_seq_hash
        matching = [
            ref for ref in refs if AdaptiveSeqCodec.get_seq_hash(ref) == ref_hash
        ]
        assert len(matching) == 1
        assert AdaptiveSeqCodec.decode(frame, matching[0]) == seq
    assert AdaptiveSeqCodec.encode_with_best_reference(seqs[0], refs) == frames[0]
    explicit = AdaptiveSeqCodec.encode_with_best_reference(
        seqs[0], refs, codec_id=SeqCodecId.DNA_COMPACT
    )
    assert AdaptiveSeqCodec.get_info(explicit).codec_id == SeqCodecId.DNA_COMPACT
    assert AdaptiveSeqCodec.decode(explicit, refs[0]) == seqs[0]


def test_best_reference_rejects_invalid_requests() -> None:
    """Test best reference rejects invalid requests."""
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.encode_with_best_reference("ac", [])
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.encode_with_best_reference(
            "ac", ["ac"], codec_id=SeqCodecId.GZIP
        )
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.encode_with_best_reference("ac*", ["ac"])
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.encode_with_best_reference(
            "u", ["ac"], alphabet=Alphabet.DNA_ACGT
        )
    with pytest.raises(ValueError):
        AdaptiveSeqCodec.encode_with_best_reference(
            "ac", ["ac"], alphabet=Alphabet.PROTEIN
        )
    with pytest.raises(TypeError):
        AdaptiveSeqCodec.encode_with_best_reference("ac", [None])  # type: ignore[list-item]


def test_best_reference_supports_legacy_mixed_nucleotides() -> None:
    """Test best reference supports legacy mixed nucleotides."""
    frame = AdaptiveSeqCodec.encode_with_best_reference("tu" * 100, ["tu" * 100])
    assert AdaptiveSeqCodec.decode(frame, "tu" * 100) == "tu" * 100
