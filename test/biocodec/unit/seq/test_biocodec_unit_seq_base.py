"""Verify the shared sequence codec contract."""

import base64
import inspect

import pytest

from gen_epix.biocodec import (
    SEQ_TYPE_SYMBOLS_MAP,
    CodecId,
    DnaCompactSeqCodec,
    GzipSeqCodec,
    JdnaSeqCodec,
    ReferenceMode,
    SeqCodec,
    SeqCodecCapability,
    SeqType,
)


def test_base_codec_requires_all_public_operations() -> None:
    assert inspect.isabstract(SeqCodec)
    assert SeqCodec.__abstractmethods__ == {
        "encode",
        "decode",
        "get_info",
        "get_seq_info",
    }
    with pytest.raises(TypeError):
        SeqCodec()


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_codecs_implement_base_contract(codec: type[SeqCodec]) -> None:
    reference = None if codec is GzipSeqCodec else "acgtacgt"
    sequence = "acgta"
    frame = codec.encode([sequence], reference)[0]

    assert codec.decode([frame], reference) == [sequence]
    assert codec.get_seq_info(frame).length == len(sequence)
    assert codec.get_ref_seq_id(frame) == codec.get_seq_info(frame).ref_seq_id


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, JdnaSeqCodec])
def test_reference_metadata_exposes_first_128_bits(codec: type[SeqCodec]) -> None:
    import hashlib

    frame = codec.encode(["acgt"], "")[0]
    info = codec.get_info(frame)
    assert info.content_hash == hashlib.sha256(b"acgt").digest()[:16]
    assert info.ref_seq_hash == hashlib.sha256(b"").digest()[:16]
    assert info.ref_based is True
    assert info.seq_hash is not None


@pytest.mark.parametrize(
    ("codec", "encoded", "reference", "expected"),
    [
        (
            GzipSeqCodec,
            "H4sIAAAAAAAC/3N01nUPCQUAfovOiAYAAAA=",
            None,
            "acgtu",
        ),
        (
            DnaCompactSeqCodec,
            "RE5BQwEAAAAAAAAAAAYAAAAAAAAAGOo8caHKhVXUQ2rIlvEYVnS/Bh0Uk/"
            "y4OIwCqVVjTG0jAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
            "AQAAAAAP8z3LyWVeQAAAAADDc/U2b8n6dKBBvaU8Hh53xGBW+Pa/WxHMRwL+C7MPLQ==",
            None,
            "actugn",
        ),
        (
            JdnaSeqCodec,
            "SkROQQEBAAAAAAAAAAAAAAAAAAAAFOOwxEKY/BwUmvv0yJlvuSQnrkHkZ"
            "JuTTKSVmRt4UrhV47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3hSu"
            "FUfiwgAAAAAAAD/AwAAAAAAAAAAAPhRdZQ1I0GUJ5fU477XUWSGFA+Jvb22chSmx19rjVlW",
            "",
            "",
        ),
        (
            DnaCompactSeqCodec,
            "RE5BQwEBAAAAAAAAAAAAAAAAAAAADeOwxEKY/BwUmvv0yJlvuSQnrkHkZ"
            "JuTTKSVmRt4UrhV47DEQpj8HBSa+/TImW+5JCeuQeRkm5NMpJWZG3h"
            "SuFUAAAAAAAAAAEAAAAAAzKhgMw7Nz+bql4VttYZ4LpkErgtBZH+uGNY3uu3ekOk=",
            "",
            "",
        ),
        (
            JdnaSeqCodec,
            "SkROQQEBAAAAAAAAAAYAAAAAAAAAGeo8caHKhVXUQ2rIlvEYVnS/Bh0Uk/"
            "y4OIwCqVVjTG0jRFzYYKYtKSNL9Z7WpOnDiH8XNH969BL8scvn/ie9TvY"
            "fiwgAAAAAAAD/Y2JjNNEHADhfsIgFAAAAoVeOkLKgPeqWeGJEs3B3E+xHWrmbbFq9ajkUC6iF544=",
            "acgtu",
            "actugn",
        ),
    ],
)
def test_legacy_frames_remain_decodable(
    codec: type[SeqCodec], encoded: str, reference: str | None, expected: str
) -> None:
    assert codec.decode([base64.b64decode(encoded)], reference) == [expected]


_CAPABILITY = SeqCodecCapability(
    codec_id=CodecId.JDNA,
    write_version=2,
    read_versions=frozenset({1, 2}),
    seq_types=frozenset(SEQ_TYPE_SYMBOLS_MAP),
    reference_mode=ReferenceMode.REQUIRED,
    reference_types=frozenset({SeqType.PROTEIN_EXTENDED_AMBIGUOUS_STOP}),
)


def test_validate_encode_args_detects_types_per_canonical_target() -> None:
    targets, reference = SeqCodec.validate_encode_args(
        _CAPABILITY, ["ACG-N", "acgu", "tu", "", "o*-"], "", False, SeqType.AUTO_DETECT
    )
    assert targets == [
        (b"acg-n", SeqType.DNA_ACGTN_GAPPED),
        (b"acgu", SeqType.RNA_ACGU),
        (b"tu", SeqType.PROTEIN_EXTENDED),
        (b"", SeqType.DNA_ACGT),
        (b"o*-", SeqType.PROTEIN_EXTENDED_STOP_GAPPED),
    ]
    assert reference == b""


def test_validate_encode_args_preserves_explicit_type_after_filtering() -> None:
    targets, _ = SeqCodec.validate_encode_args(
        _CAPABILITY, ["A-CG"], "ACGT", True, SeqType.PROTEIN_GAPPED
    )
    assert targets == [(b"acg", SeqType.PROTEIN_GAPPED)]


@pytest.mark.parametrize("seq_type", list(SEQ_TYPE_SYMBOLS_MAP))
def test_validate_encode_args_accepts_each_explicit_alphabet(seq_type: SeqType) -> None:
    sequence = "".join(sorted(SEQ_TYPE_SYMBOLS_MAP[seq_type]))
    targets, _ = SeqCodec.validate_encode_args(
        _CAPABILITY, [sequence], "", False, seq_type
    )
    assert targets == [(sequence.encode("ascii"), seq_type)]


@pytest.mark.parametrize(
    ("targets", "reference", "filter_gaps", "seq_type", "exception"),
    [
        (["acgt"], None, False, SeqType.DNA_ACGT, ValueError),
        (["acgt"], "ac-gt", False, SeqType.DNA_ACGT, ValueError),
        (["ac?t"], "", False, SeqType.AUTO_DETECT, ValueError),
        (["acgu"], "", False, SeqType.DNA_ACGT, ValueError),
        (["á"], "", False, SeqType.AUTO_DETECT, ValueError),
        (["acgt"], "", False, 1, TypeError),
        (["acgt"], "", 1, SeqType.AUTO_DETECT, TypeError),
    ],
)
def test_validate_encode_args_rejects_invalid_requests(
    targets: list[str],
    reference: str | None,
    filter_gaps: bool,
    seq_type: SeqType,
    exception: type[Exception],
) -> None:
    with pytest.raises(exception):
        SeqCodec.validate_encode_args(
            _CAPABILITY, targets, reference, filter_gaps, seq_type
        )
