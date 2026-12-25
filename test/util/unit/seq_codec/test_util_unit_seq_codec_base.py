"""Verify the shared sequence codec contract."""

import inspect

import pytest

from gen_epix.util.seq_codec import BaseSeqCodec, DnaCompactSeqCodec, JdnaSeqCodec


def test_base_codec_requires_all_public_operations() -> None:
    assert inspect.isabstract(BaseSeqCodec)
    assert BaseSeqCodec.__abstractmethods__ == {
        "encode",
        "decode",
        "get_seq_info",
    }
    with pytest.raises(TypeError):
        BaseSeqCodec()


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, JdnaSeqCodec])
def test_codecs_implement_base_contract(codec: type[BaseSeqCodec]) -> None:
    reference = "acgtacgt"
    sequence = "acgta"
    frame = codec.encode([sequence], reference)[0]

    assert codec.decode([frame], reference) == [sequence]
    assert codec.get_seq_info(frame).length == len(sequence)
    assert codec.get_ref_seq_id(frame) == codec.get_seq_info(frame).ref_seq_id
