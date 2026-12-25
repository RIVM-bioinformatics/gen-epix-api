"""Verify the supported biological alphabets and codec identifiers."""

import pytest

from gen_epix.biocodec.seq.enum import SEQ_TYPE_SYMBOLS_MAP, CodecId, SeqType


def test_sequence_alphabets_include_all_gapped_and_extended_variants() -> None:
    assert len(SEQ_TYPE_SYMBOLS_MAP) == 28
    assert SeqType.AUTO_DETECT not in SEQ_TYPE_SYMBOLS_MAP
    for value in range(1, 11):
        assert SEQ_TYPE_SYMBOLS_MAP[SeqType(value + 10)] == (
            SEQ_TYPE_SYMBOLS_MAP[SeqType(value)] | {"-"}
        )
    for value in range(21, 25):
        assert SEQ_TYPE_SYMBOLS_MAP[SeqType(value)] == (
            SEQ_TYPE_SYMBOLS_MAP[SeqType(value - 14)] | {"u", "o"}
        )
        assert SEQ_TYPE_SYMBOLS_MAP[SeqType(value + 4)] == (
            SEQ_TYPE_SYMBOLS_MAP[SeqType(value)] | {"-"}
        )
    with pytest.raises(TypeError):
        SEQ_TYPE_SYMBOLS_MAP[SeqType.DNA_ACGT] = frozenset()  # type: ignore[index]


def test_codec_identifiers_match_wire_signatures() -> None:
    assert CodecId.GZIP.value.to_bytes(2, "big") == b"\x1f\x8b"
    assert CodecId.DNA_COMPACT.value + 1 == CodecId.JDNA.value
