"""Verify the supported biological alphabets and codec identifiers."""

import pytest

from gen_epix.biocodec.seq.enum import ALPHABET_SYMBOLS_MAP, Alphabet, SeqCodecId


def test_sequence_alphabets_include_all_gapped_and_extended_variants() -> None:
    """Test sequence alphabets include all gapped and extended variants."""
    assert len(ALPHABET_SYMBOLS_MAP) == 28
    assert Alphabet.AUTO_DETECT not in ALPHABET_SYMBOLS_MAP
    for value in range(1, 11):
        assert ALPHABET_SYMBOLS_MAP[Alphabet(value + 10)] == (
            ALPHABET_SYMBOLS_MAP[Alphabet(value)] | {"-"}
        )
    for value in range(21, 25):
        assert ALPHABET_SYMBOLS_MAP[Alphabet(value)] == (
            ALPHABET_SYMBOLS_MAP[Alphabet(value - 14)] | {"u", "o"}
        )
        assert ALPHABET_SYMBOLS_MAP[Alphabet(value + 4)] == (
            ALPHABET_SYMBOLS_MAP[Alphabet(value)] | {"-"}
        )
    with pytest.raises(TypeError):
        ALPHABET_SYMBOLS_MAP[Alphabet.DNA_ACGT] = frozenset()  # type: ignore[index]


def test_codec_identifiers_match_wire_signatures() -> None:
    """Test codec identifiers match wire signatures."""
    assert SeqCodecId.GZIP.value.to_bytes(2, "big") == b"\x1f\x8b"
    assert SeqCodecId.DNA_COMPACT.value + 1 == SeqCodecId.JDNA.value
