import pytest

from gen_epix.util import (
    decode_dna_compact_base64_seqs,
    decode_jdna_base64_seqs,
    encode_seqs_as_dna_compact_base64,
    encode_seqs_as_jdna_base64,
)


@pytest.mark.parametrize("ref_seq", [None, "ACGT"])
def test_dna_compact_base64_round_trip(ref_seq: str | None) -> None:
    encoded = encode_seqs_as_dna_compact_base64(["ACGTU", "N"], ref_seq)
    assert decode_dna_compact_base64_seqs(encoded, ref_seq, 5) == ["acgtu", "n"]


def test_dna_compact_base64_rejects_invalid_input_and_length() -> None:
    with pytest.raises(ValueError):
        decode_dna_compact_base64_seqs(["not base64!"])
    encoded = encode_seqs_as_dna_compact_base64(["ACGT"])
    with pytest.raises(ValueError, match="exceeds"):
        decode_dna_compact_base64_seqs(encoded, max_decoded_length=3)


@pytest.mark.parametrize("reference", ["", "ACGT"])
def test_jdna_base64_round_trip(reference: str) -> None:
    encoded = encode_seqs_as_jdna_base64(["ACGTU", "N"], reference)
    assert decode_jdna_base64_seqs(encoded, reference, 5) == ["acgtu", "n"]


def test_jdna_base64_rejects_invalid_input_and_length() -> None:
    with pytest.raises(ValueError):
        decode_jdna_base64_seqs(["not base64!"], "")
    with pytest.raises(ValueError):
        decode_jdna_base64_seqs(["é"], "")
    with pytest.raises(TypeError):
        decode_jdna_base64_seqs("not a list", "")
    encoded = encode_seqs_as_jdna_base64(["ACGT"], "")
    with pytest.raises(ValueError, match="exceeds"):
        decode_jdna_base64_seqs(encoded, "", 3)
