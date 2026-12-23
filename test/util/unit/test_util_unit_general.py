import pytest

from gen_epix.util import (
    compress_seqs_with_dna_compact_base64,
    decompress_dna_compact_base64_seqs,
)


@pytest.mark.parametrize("ref_seq", [None, "ACGT"])
def test_dna_compact_base64_round_trip(ref_seq: str | None) -> None:
    encoded = compress_seqs_with_dna_compact_base64(["ACGTU", "N"], ref_seq)
    assert decompress_dna_compact_base64_seqs(encoded, ref_seq, 5) == ["acgtu", "n"]


def test_dna_compact_base64_rejects_invalid_input_and_length() -> None:
    with pytest.raises(ValueError):
        decompress_dna_compact_base64_seqs(["not base64!"])
    encoded = compress_seqs_with_dna_compact_base64(["ACGT"])
    with pytest.raises(ValueError, match="exceeds"):
        decompress_dna_compact_base64_seqs(encoded, max_decoded_length=3)
