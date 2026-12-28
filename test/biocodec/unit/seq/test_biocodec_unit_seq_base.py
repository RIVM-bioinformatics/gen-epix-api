"""Verify the shared sequence codec contract."""

# These assertions preserve exact empty-list return shapes.
# pylint: disable=use-implicit-booleaness-not-comparison

import base64
import gzip
import hashlib
import inspect
from io import BytesIO, StringIO, UnsupportedOperation
from pathlib import Path

import pytest

from gen_epix.biocodec import (
    ALPHABET_SYMBOLS_MAP,
    AdaptiveSeqCodec,
    Alphabet,
    DnaCompactSeqCodec,
    GzipSeqCodec,
    JdnaSeqCodec,
    RefSeqMode,
    SeqCodec,
    SeqCodecId,
    SeqCodecSpec,
    UnsupportedOperationError,
)


@pytest.mark.parametrize("payload_encoding", ["base64", "hex"])
def test_fasta_native_frames_and_stream_ownership(payload_encoding: str) -> None:
    """Preserve duplicate headers and leave borrowed streams open."""
    source = BytesIO(gzip.compress(b">same desc\r\nA-\r\nCG\r\n>same desc\nTT\n"))
    encoded = StringIO()
    GzipSeqCodec.encode_fasta(
        source, encoded, filter_gaps=True, payload_encoding=payload_encoding
    )
    assert not source.closed
    encoded.seek(0)
    records = list(SeqCodec.read_fasta_records(encoded))
    unpack = base64.b64decode if payload_encoding == "base64" else bytes.fromhex
    assert [(header, gzip.decompress(unpack(data))) for header, data in records] == [
        ("same desc", b"acg"),
        ("same desc", b"tt"),
    ]
    encoded.seek(0)
    decoded = StringIO()
    AdaptiveSeqCodec.decode_fasta(
        encoded, decoded, max_decoded_length=3, payload_encoding=payload_encoding
    )
    assert not encoded.closed
    assert decoded.getvalue() == ">same desc\nacg\n>same desc\ntt\n"


def test_fasta_reference_round_trip(tmp_path: Path) -> None:
    """Reuse a single forward-only reference across target records."""
    reference = StringIO(">ref\nacgtacgt\n")
    targets = ">a\nacgtacgt\n>b\nacgtacga\n"
    path = tmp_path / "encoded.fa"
    JdnaSeqCodec.encode_fasta(StringIO(targets), path, reference=reference)
    reference.seek(0)
    decoded = StringIO()
    AdaptiveSeqCodec.decode_fasta(path, decoded, reference=reference)
    assert decoded.getvalue() == targets


@pytest.mark.parametrize("payload_encoding", ["base64", "hex"])
def test_fasta_rejects_embedded_spaces(payload_encoding: str) -> None:
    """Reject invalid payload characters even inside a valid frame."""
    frame = GzipSeqCodec.encode("acgt")
    data = (
        frame.hex() if payload_encoding == "hex" else base64.b64encode(frame).decode()
    )
    with pytest.raises(ValueError, match="Record 1"):
        GzipSeqCodec.decode_fasta(
            StringIO(f">bad\n{data[:2]} {data[2:]}\n"),
            StringIO(),
            payload_encoding=payload_encoding,
        )


def test_fasta_rejects_invalid_settings_before_writing(tmp_path: Path) -> None:
    """Keep existing output intact on invalid options or conflicting paths."""
    path = tmp_path / "source.fa"
    path.write_text(">ref\nacgt\n", encoding="ascii")
    alias = tmp_path / "alias"
    alias.hardlink_to(path)
    with pytest.raises(ValueError, match="Output"):
        GzipSeqCodec.encode_fasta(path, alias)
    with pytest.raises(ValueError, match="Output"):
        JdnaSeqCodec.encode_fasta(StringIO(), path, reference=path)
    with pytest.raises(ValueError, match="payload encoding"):
        GzipSeqCodec.encode_fasta(StringIO(), path, payload_encoding="other")
    with pytest.raises(ValueError, match="non-negative"):
        GzipSeqCodec.decode_fasta(StringIO(), path, max_decoded_length=-1)
    stream = StringIO()
    with pytest.raises(ValueError, match="Output"):
        GzipSeqCodec.encode_fasta(stream, stream)
    assert path.read_text(encoding="ascii") == ">ref\nacgt\n"


@pytest.mark.parametrize("compressed", [False, True])
@pytest.mark.parametrize("as_string", [False, True])
def test_read_fasta_streams_contigs(
    tmp_path: Path, compressed: bool, as_string: bool
) -> None:
    """Test read FASTA streams contigs."""
    file = tmp_path / ("sequences.txt" if compressed else "sequences.gz")
    content = ">first description\r\nACg\r\n t N \n\n>empty\r\n>third\ncc\r\n"
    data = content.encode("utf-8")
    file.write_bytes(gzip.compress(data) if compressed else data)

    sequences = GzipSeqCodec.read_fasta(str(file) if as_string else file)
    assert iter(sequences) is sequences
    assert next(sequences) == "ACg t N "
    assert list(sequences) == ["", "cc"]


@pytest.mark.parametrize("compressed", [False, True])
def test_read_fasta_defers_later_decode_errors(
    tmp_path: Path, compressed: bool
) -> None:
    """Test read FASTA defers later decode errors."""
    file = tmp_path / "sequences"
    data = b">first\nacgt\n>second\n" + b"a" * 20000 + b"\n\xff"
    file.write_bytes(gzip.compress(data) if compressed else data)

    sequences = SeqCodec.read_fasta(file)
    assert next(sequences) == "acgt"
    with pytest.raises(UnicodeDecodeError):
        next(sequences)


@pytest.mark.parametrize("content", ["", "\n\r\n"])
def test_read_fasta_empty_file(tmp_path: Path, content: str) -> None:
    """Test read FASTA empty file."""
    file = tmp_path / "empty.fasta"
    file.write_text(content, encoding="utf-8")
    assert list(SeqCodec.read_fasta(file)) == []


def test_read_fasta_rejects_sequence_before_header(tmp_path: Path) -> None:
    """Test read FASTA rejects sequence before header."""
    file = tmp_path / "malformed.fasta"
    file.write_text("acgt\n>first\nacgt\n", encoding="utf-8")
    with pytest.raises(ValueError, match="precedes its header"):
        list(SeqCodec.read_fasta(file))


def test_read_fasta_opens_lazily(tmp_path: Path) -> None:
    """Test read FASTA opens lazily."""
    sequences = SeqCodec.read_fasta(tmp_path / "missing.fasta")
    with pytest.raises(FileNotFoundError):
        next(sequences)


@pytest.mark.parametrize("compressed", [False, True])
def test_read_fasta_stream_preserves_caller_ownership(compressed: bool) -> None:
    """Test read FASTA stream preserves caller ownership."""
    content = ">first\r\nACg\n t N \r\n>second\nxyz\n"
    if compressed:
        stream = BytesIO(b"prefix" + gzip.compress(content.encode("utf-8")))
    else:
        stream = StringIO("prefix" + content)
    stream.seek(len("prefix"))

    sequences = SeqCodec.read_fasta(stream)
    assert next(sequences) == "ACg t N "
    sequences.close()
    assert not stream.closed
    stream.seek(len("prefix"))
    assert list(SeqCodec.read_fasta(stream)) == ["ACg t N ", "xyz"]
    assert not stream.closed


def test_read_fasta_rejects_bad_gzip_without_closing_stream() -> None:
    """Test read FASTA rejects bad gzip without closing stream."""
    stream = BytesIO(b"not gzip")
    with pytest.raises(gzip.BadGzipFile):
        list(SeqCodec.read_fasta(stream))
    assert not stream.closed


def test_read_fasta_accepts_nonseekable_gzip_stream() -> None:
    """Test read FASTA accepts nonseekable gzip stream."""

    class NonSeekableStream(BytesIO):
        """Provide a byte stream that rejects seeking."""

        def seek(self, offset: int, whence: int = 0) -> int:
            """Reject seeking on this test stream.

            Raises:
                UnsupportedOperation: Seeking is intentionally unsupported.
            """
            raise UnsupportedOperation("not seekable")

    stream = NonSeekableStream(gzip.compress(b">first\r\nacGT\n"))
    assert list(SeqCodec.read_fasta(stream)) == ["acGT"]
    assert not stream.closed


@pytest.mark.parametrize("compressed", [False, True])
def test_read_fasta_uses_requested_encoding(tmp_path: Path, compressed: bool) -> None:
    """Test read FASTA uses requested encoding."""
    file = tmp_path / "sequences"
    data = ">first\nac\u00e9\n".encode("latin-1")
    file.write_bytes(gzip.compress(data) if compressed else data)
    with pytest.raises(UnicodeDecodeError):
        list(SeqCodec.read_fasta(file))
    assert list(SeqCodec.read_fasta(file, encoding="latin-1")) == ["ac\u00e9"]


def test_read_fasta_stream_encoding_and_text_stream() -> None:
    """Test read FASTA stream encoding and text stream."""
    content = ">first\nac\u00e9\n"
    stream = BytesIO(gzip.compress(content.encode("latin-1")))
    with pytest.raises(UnicodeDecodeError):
        list(SeqCodec.read_fasta(stream))
    assert not stream.closed
    stream.seek(0)
    assert list(SeqCodec.read_fasta(stream, encoding="latin-1")) == ["ac\u00e9"]
    text = StringIO(content)
    assert list(SeqCodec.read_fasta(text)) == ["ac\u00e9"]
    assert not text.closed


def test_read_fasta_rejects_unknown_encoding(tmp_path: Path) -> None:
    """Test read FASTA rejects unknown encoding."""
    file = tmp_path / "sequences"
    file.write_bytes(b">first\nacgt\n")
    with pytest.raises(LookupError):
        list(SeqCodec.read_fasta(file, encoding="unknown-encoding"))


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (">reference description\r\nACg\n t N \r\n", "ACg t N "),
        (">empty\n", ""),
    ],
)
@pytest.mark.parametrize("compressed", [False, True])
def test_read_reference_fasta_returns_sole_contig(
    tmp_path: Path, content: str, expected: str, compressed: bool
) -> None:
    """Test read reference FASTA returns its sole contig."""
    file = tmp_path / "reference.fasta"
    data = content.encode("ascii")
    file.write_bytes(gzip.compress(data) if compressed else data)
    assert SeqCodec.read_reference_fasta(file) == expected


@pytest.mark.parametrize(
    "content",
    ["", ">first\nacgt\n>second\ntt\n", ">first\n>second\n"],
)
def test_read_reference_fasta_rejects_zero_or_multiple_contigs(
    tmp_path: Path, content: str
) -> None:
    """Test read reference FASTA requires exactly one contig."""
    file = tmp_path / "reference.fasta"
    file.write_text(content, encoding="ascii")
    with pytest.raises(ValueError, match="exactly one contig"):
        SeqCodec.read_reference_fasta(file)


def test_read_reference_fasta_forwards_stream_and_encoding() -> None:
    """Test read reference FASTA forwards its stream and encoding."""
    stream = BytesIO(gzip.compress(">reference\ncaf\xe9\n".encode("latin-1")))
    assert SeqCodec.read_reference_fasta(stream, encoding="latin-1") == "caf\u00e9"
    assert not stream.closed


def test_read_reference_fasta_accepts_text_stream() -> None:
    """Test read reference FASTA accepts a text stream."""
    stream = StringIO(">reference\nacgt\n")
    assert SeqCodec.read_reference_fasta(stream) == "acgt"
    assert not stream.closed


def test_base_codec_requires_all_public_operations() -> None:
    """Test base codec requires all public operations."""
    assert inspect.isabstract(SeqCodec)
    assert SeqCodec.__abstractmethods__ == {
        "_encode_many",
        "_decode_many",
        "estimate_encoded_size",
        "get_info",
        "get_seq_info",
    }
    with pytest.raises(TypeError):
        SeqCodec()  # pylint: disable=abstract-class-instantiated


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_codecs_implement_base_contract(codec: type[SeqCodec]) -> None:
    """Test codecs implement base contract."""
    reference = None if codec is GzipSeqCodec else "acgtacgt"
    sequence = "acgta"
    frame = codec.encode_many([sequence], reference)[0]

    assert codec.decode_many([frame], reference) == [sequence]
    assert codec.get_seq_info(frame).length == len(sequence)
    assert codec.get_ref_seq_id(frame) == codec.get_seq_info(frame).ref_seq_id


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_singular_and_iterable_batch_operations(codec: type[SeqCodec]) -> None:
    """Test singular and iterable batch operations."""
    reference = None if codec is GzipSeqCodec else "acgt"
    frame = codec.encode("ACGT", reference)
    assert isinstance(frame, bytes)
    assert codec.decode(encoded_seq=frame, ref_seq=reference) == "acgt"
    frames = codec.encode_many(iter(("ACGT", "", "tt")), reference)
    assert codec.decode_many(iter(frames), reference) == ["acgt", "", "tt"]


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_streams_are_lazy_and_propagate_later_errors(codec: type[SeqCodec]) -> None:
    """Test streams are lazy and propagate later errors."""
    reference = None if codec is GzipSeqCodec else "acgt"
    consumed: list[str] = []

    def targets():
        for sequence in ("ACGT", "invalid?"):
            consumed.append(sequence)
            yield sequence

    encoded = codec.encode_stream(targets(), reference)
    assert consumed == []
    frame = next(encoded)
    assert consumed == ["ACGT"]
    with pytest.raises(ValueError):
        next(encoded)
    assert consumed == ["ACGT", "invalid?"]
    decoded = codec.decode_stream(iter((frame, b"invalid")), reference)
    assert next(decoded) == "acgt"
    with pytest.raises(ValueError):
        next(decoded)


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_capabilities_validation_and_empty_streams(codec: type[SeqCodec]) -> None:
    """Test spec validation and empty streams."""
    reference = None if codec is GzipSeqCodec else "acgt"
    frame = codec.encode("acgt", reference)
    assert codec.get_spec().supports_streaming
    assert codec.get_spec().codec_id == codec.get_info(frame).codec_id
    assert codec.get_dependencies(frame) == codec.get_info(frame).dependencies
    codec.validate(frame, full=False)
    codec.validate(frame, ref_seq=reference, max_decoded_length=4)
    with pytest.raises(ValueError):
        codec.validate(frame, ref_seq=reference, max_decoded_length=3)
    with pytest.raises(ValueError):
        codec.validate(frame[:-1], ref_seq=reference)
    with pytest.raises(TypeError):
        list(codec.encode_stream([], reference, filter_gaps=1))  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        list(codec.decode_stream([], reference, max_decoded_length=-1))


@pytest.mark.parametrize("source", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
@pytest.mark.parametrize("target", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_transcode_across_codecs(
    source: type[SeqCodec], target: type[SeqCodec]
) -> None:
    """Test transcode across codecs."""
    source_reference = None if source is GzipSeqCodec else "acgt"
    target_reference = None if target is GzipSeqCodec else "tttt"
    frames = source.encode_many(["ACGTU", "", "tgg"], source_reference)

    converted = source.transcode(
        frames[0], target, ref_seq=source_reference, target_ref_seq=target_reference
    )
    assert target.decode(converted, target_reference) == "acgtu"
    batch = source.transcode_many(
        iter(frames), target, ref_seq=source_reference, target_ref_seq=target_reference
    )
    assert target.decode_many(batch, target_reference) == ["acgtu", "", "tgg"]
    stream = source.transcode_stream(
        iter(frames), target, ref_seq=source_reference, target_ref_seq=target_reference
    )
    assert target.decode_many(stream, target_reference) == ["acgtu", "", "tgg"]
    assert target.get_spec().supports_transcoding


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, JdnaSeqCodec])
def test_transcode_changes_reference(codec: type[SeqCodec]) -> None:
    """Test transcode changes reference."""
    frame = codec.encode("acgtryn", "acgt")
    converted = codec.transcode(frame, codec, ref_seq="acgt", target_ref_seq="tttt")
    assert codec.decode(converted, "tttt") == "acgtryn"
    assert codec.get_ref_seq_id(converted) != codec.get_ref_seq_id(frame)
    with pytest.raises(ValueError, match="[Rr]eference"):
        codec.decode(converted, "acgt")


def test_transcode_stream_is_lazy_and_checks_empty_stream_options() -> None:
    """Test transcode stream is lazy and checks empty stream options."""
    consumed: list[bytes] = []
    frame = GzipSeqCodec.encode("acgt")

    def frames():
        for item in (frame, b"invalid"):
            consumed.append(item)
            yield item

    stream = GzipSeqCodec.transcode_stream(
        frames(), JdnaSeqCodec, target_ref_seq="acgt"
    )
    assert consumed == []
    assert JdnaSeqCodec.decode(next(stream), "acgt") == "acgt"
    with pytest.raises(ValueError):
        next(stream)
    assert consumed == [frame, b"invalid"]
    with pytest.raises(ValueError, match="reference"):
        list(GzipSeqCodec.transcode_stream([], JdnaSeqCodec))
    with pytest.raises(TypeError, match="codec"):
        GzipSeqCodec.transcode(frame, SeqCodec)
    with pytest.raises(ValueError, match="length"):
        GzipSeqCodec.transcode(frame, DnaCompactSeqCodec, max_decoded_length=3)
    with pytest.raises(ValueError):
        GzipSeqCodec.transcode_many([frame, b"invalid"], DnaCompactSeqCodec)


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_decode_region_and_unsupported_index(codec: type[SeqCodec]) -> None:
    """Test decode region and unsupported index."""
    reference = None if codec is GzipSeqCodec else "acgt"
    frame = codec.encode("acgtryn", reference)
    assert codec.decode_region(frame, 1, 4, reference) == "cgt"
    assert codec.decode_region(frame, 7, 7, reference) == ""
    for start, end in [(-1, 1), (2, 1), (0, 8), (True, 1)]:
        with pytest.raises(ValueError):
            codec.decode_region(frame, start, end, reference)
    with pytest.raises(ValueError):
        codec.decode_region(frame, 0, 1, reference, max_decoded_length=6)
    with pytest.raises(ValueError):
        codec.decode_region(frame[:-1], 0, 1, reference)
    with pytest.raises(UnsupportedOperationError):
        codec.build_index(frame, reference)
    assert issubclass(UnsupportedOperationError, ValueError)
    assert not codec.get_spec().supports_random_access


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec])
def test_size_estimate_validates_without_encoding(
    codec: type[SeqCodec], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test size estimate validates without encoding."""
    reference = None if codec is GzipSeqCodec else "acgt"

    def fail_if_encoding(*_args: object, **_kwargs: object) -> None:
        pytest.fail("Size estimation must not encode a sequence")

    if codec is GzipSeqCodec:
        monkeypatch.setattr(gzip, "compress", fail_if_encoding)
    elif codec is DnaCompactSeqCodec:
        monkeypatch.setattr(codec, "_encode_matches", fail_if_encoding)
    else:
        monkeypatch.setattr(codec, "_encode_records", fail_if_encoding)
    estimate = codec.estimate_encoded_size("AC-GT", reference, filter_gaps=True)
    assert estimate > 0
    assert estimate == codec.estimate_encoded_size(seq="ACGT", ref_seq=reference)
    with pytest.raises(ValueError):
        codec.estimate_encoded_size("acgt?", reference)
    with pytest.raises(TypeError):
        codec.estimate_encoded_size("acgt", reference, filter_gaps=1)  # type: ignore[arg-type]


def test_size_estimate_validates_reference_mode() -> None:
    """Test size estimate validates reference mode."""
    with pytest.raises(ValueError):
        GzipSeqCodec.estimate_encoded_size("acgt", "acgt")
    with pytest.raises(ValueError):
        JdnaSeqCodec.estimate_encoded_size("acgt")
    with pytest.raises(ValueError):
        DnaCompactSeqCodec.estimate_encoded_size("acgt", "acgt?")


@pytest.mark.parametrize("codec", [DnaCompactSeqCodec, JdnaSeqCodec])
def test_reference_metadata_exposes_first_128_bits(codec: type[SeqCodec]) -> None:
    """Test reference metadata exposes first 128 bits."""
    frame = codec.encode_many(["acgt"], "")[0]
    info = codec.get_info(frame)
    assert info.seq_hash == hashlib.sha256(b"acgt").digest()[:16]
    assert info.ref_seq_hash == hashlib.sha256(b"").digest()[:16]
    assert info.ref_based is True
    assert info.seq_id is not None


@pytest.mark.parametrize(
    ("codec", "encoded", "reference", "expected"),
    [
        (
            GzipSeqCodec,
            "H4sIAAAAAAAC/3N01nUPCQUAfovOiAYAAAA=",
            None,
            "ac-gtu",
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
def test_legacy_custom_frames_are_rejected(
    codec: type[SeqCodec], encoded: str, reference: str | None, expected: str
) -> None:
    """Test legacy custom frames are rejected."""
    decoded = base64.b64decode(encoded)
    if codec is GzipSeqCodec:
        assert codec.decode_many([decoded], reference) == [expected]
    else:
        with pytest.raises(ValueError):
            codec.decode_many([decoded], reference)


_SPEC = SeqCodecSpec(
    codec_id=SeqCodecId.JDNA,
    write_version=2,
    read_versions=frozenset({1, 2}),
    supported_alphabets=frozenset(ALPHABET_SYMBOLS_MAP),
    ref_seq_mode=RefSeqMode.REQUIRED,
)


def test_validate_encode_args_detects_types_per_canonical_target() -> None:
    """Test validate encode args detects types per canonical target."""
    targets, reference = SeqCodec.validate_encode_args(
        _SPEC, ["ACG-N", "acgu", "tu", "", "o*-"], "", False, Alphabet.AUTO_DETECT
    )
    assert targets == [
        (b"acg-n", Alphabet.DNA_ACGTN_GAPPED),
        (b"acgu", Alphabet.RNA_ACGU),
        (b"tu", Alphabet.PROTEIN_EXTENDED),
        (b"", Alphabet.DNA_ACGT),
        (b"o*-", Alphabet.PROTEIN_EXTENDED_STOP_GAPPED),
    ]
    assert reference == b""


def test_validate_encode_args_preserves_explicit_type_after_filtering() -> None:
    """Test validate encode args preserves explicit type after filtering."""
    targets, _ = SeqCodec.validate_encode_args(
        _SPEC, ["A-CG"], "ACGT", True, Alphabet.PROTEIN_GAPPED
    )
    assert targets == [(b"acg", Alphabet.PROTEIN_GAPPED)]


@pytest.mark.parametrize("alphabet", list(ALPHABET_SYMBOLS_MAP))
def test_validate_encode_args_accepts_each_explicit_alphabet(
    alphabet: Alphabet,
) -> None:
    """Test validate encode args accepts each explicit alphabet."""
    sequence = "".join(sorted(ALPHABET_SYMBOLS_MAP[alphabet]))
    targets, _ = SeqCodec.validate_encode_args(_SPEC, [sequence], "", False, alphabet)
    assert targets == [(sequence.encode("ascii"), alphabet)]


@pytest.mark.parametrize(
    ("targets", "reference", "filter_gaps", "alphabet", "exception"),
    [
        (["acgt"], None, False, Alphabet.DNA_ACGT, ValueError),
        (["acgt"], "ac-gt", False, Alphabet.DNA_ACGT, ValueError),
        (["ac?t"], "", False, Alphabet.AUTO_DETECT, ValueError),
        (["acgu"], "", False, Alphabet.DNA_ACGT, ValueError),
        (["á"], "", False, Alphabet.AUTO_DETECT, ValueError),
        (["acgt"], "", False, 1, TypeError),
        (["acgt"], "", 1, Alphabet.AUTO_DETECT, TypeError),
    ],
)
def test_validate_encode_args_rejects_invalid_requests(
    targets: list[str],
    reference: str | None,
    filter_gaps: bool,
    alphabet: Alphabet,
    exception: type[Exception],
) -> None:
    """Test validate encode args rejects invalid requests."""
    with pytest.raises(exception):
        SeqCodec.validate_encode_args(_SPEC, targets, reference, filter_gaps, alphabet)
