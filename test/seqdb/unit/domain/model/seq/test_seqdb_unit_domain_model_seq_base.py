"""Tests for sequence representation helpers."""

import base64
import gzip
import hashlib
import json
from collections.abc import Callable
from typing import Any, Self
from uuid import UUID, uuid4

import pytest
from pydantic import BaseModel, ValidationError, model_validator

from gen_epix.biocodec import DnaCompactSeqCodec, GzipSeqCodec, JdnaSeqCodec
from gen_epix.seqdb.domain import model
from gen_epix.seqdb.domain.literal import NEXTCLADE_REQUIRED_SEQ_KEYS
from gen_epix.seqdb.domain.model import ContentMixin, QualityMixin
from gen_epix.util import decode_ascii_from_gzip_base64, encode_ascii_as_gzip_base64
from test.seqdb.seq_codec_test_support import encode_dna_compact, encode_jdna


class _ContentMixinProbe(BaseModel, ContentMixin[model.enum.SeqFormat]):
    @model_validator(mode="after")
    def _validate_content(self) -> Self:
        return self


def _nextclade_sequence(**overrides: Any) -> str:
    payload: dict[str, Any] = {key: [] for key in NEXTCLADE_REQUIRED_SEQ_KEYS}
    payload["alignment_start"] = 1
    payload["alignment_end"] = 8
    payload.update(overrides)
    return json.dumps(payload)


@pytest.mark.parametrize("value", ["", "ACGTN", "line one\nline two"])
def test_gzip_base64_round_trip_is_deterministic(value: str) -> None:
    """Encode ASCII content reproducibly and recover the exact input."""
    encoded = encode_ascii_as_gzip_base64(value)

    assert encode_ascii_as_gzip_base64(value) == encoded
    assert decode_ascii_from_gzip_base64(encoded) == value


@pytest.mark.parametrize("value", ["not base64!", "", "YWJj", "é"])
def test_decode_rejects_invalid_or_non_gzip_payloads(value: str) -> None:
    """Normalize malformed base64 and gzip data to a consistent ValueError."""
    with pytest.raises(ValueError, match="not a valid base64-encoded gzip archive"):
        decode_ascii_from_gzip_base64(value)


def test_decode_rejects_invalid_deflate_data() -> None:
    """Normalize decompressor errors from a malformed gzip payload."""
    payload = base64.b64encode(bytes.fromhex("1f8b0800" + "00" * 24)).decode("ascii")

    with pytest.raises(ValueError, match="not a valid base64-encoded gzip archive"):
        decode_ascii_from_gzip_base64(payload)


def test_gzip_model_preserves_canonical_frame() -> None:
    frame = gzip.compress(b"acgt", compresslevel=1, mtime=0)
    encoded = base64.b64encode(frame).decode("ascii")
    contig = model.BaseSeq(seq=encoded, seq_format=model.enum.SeqFormat.STR_DNA_GZB64)
    assert contig.seq == encoded
    assert contig.get_nucleotide_seq() == "acgt"


def test_legacy_gapped_gzip_model_reads_persisted_metadata() -> None:
    """Reload a legacy gapped gzip row using its stored identity metadata."""
    sequence = "ac-gt"
    encoded = base64.b64encode(gzip.compress(sequence.encode("ascii"), mtime=0)).decode(
        "ascii"
    )
    persisted = {
        "id": str(model.BaseSeq.get_seq_hash(sequence)),
        "seq": encoded,
        "seq_format": model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64.value,
        "length": len(sequence),
    }

    contig = model.Contig.model_validate(persisted)

    assert contig.length == len(sequence)
    assert contig.get_nucleotide_seq() == sequence


def test_dna_compact_representation_validates_and_preserves_input() -> None:
    seq = "ACGTRYSWKMBDHVN"
    encoded_seq = encode_dna_compact([seq])[0]
    contig = model.Contig(
        seq=encoded_seq, seq_format=model.enum.SeqFormat.DNA_COMPACT_B64
    )

    assert contig.seq == encoded_seq
    assert contig.length == len(seq)
    assert contig.id == UUID(bytes=hashlib.sha256(seq.lower().encode()).digest()[:16])
    assert contig.get_nucleotide_seq() == seq.lower()


@pytest.mark.parametrize(
    ("seq_format", "content"),
    [
        (model.enum.SeqFormat.STR_DNA, "AC-GTU"),
        (
            model.enum.SeqFormat.STR_DNA_GZB64,
            encode_ascii_as_gzip_base64("AC-GTU"),
        ),
        (
            model.enum.SeqFormat.DNA_COMPACT_B64,
            encode_dna_compact(["ACGTU"])[0],
        ),
    ],
)
def test_ref_free_formats_reject_rna_symbols(
    seq_format: model.enum.SeqFormat, content: str
) -> None:
    with pytest.raises(ValidationError, match="invalid characters.*u"):
        model.Contig(seq=content, seq_format=seq_format)


def test_gzip_model_rejects_protein_symbols_accepted_by_codec() -> None:
    frame = GzipSeqCodec.encode("ac-x*")
    content = base64.b64encode(frame).decode("ascii")
    with pytest.raises(ValidationError, match="invalid characters"):
        model.Contig(seq=content, seq_format=model.enum.SeqFormat.STR_DNA_GZB64)


@pytest.mark.parametrize(
    ("seq_format", "content"),
    [
        (model.enum.SeqFormat.STR_DNA_INCL_GAP, "A-CGTRYSWKMBDHVN-"),
        (
            model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64,
            encode_ascii_as_gzip_base64("A-CGTRYSWKMBDHVN-"),
        ),
    ],
)
def test_full_iupac_dna_is_canonicalized_without_gaps(
    seq_format: model.enum.SeqFormat, content: str
) -> None:
    contig = model.Contig(seq=content, seq_format=seq_format)
    assert contig.get_nucleotide_seq() == "acgtryswkmbdhvn"
    assert contig.length == 15
    assert contig.id == model.BaseSeq.get_seq_hash("acgtryswkmbdhvn")


@pytest.mark.parametrize(
    ("seq_format", "encode"),
    [
        (model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64, encode_dna_compact),
        (model.enum.SeqFormat.JDNA_REF_BASED_B64, encode_jdna),
    ],
)
def test_reference_based_sequences_require_dna(
    seq_format: model.enum.SeqFormat,
    encode: Callable[[list[str], str | None], list[str]],
) -> None:
    contig = model.Contig(seq=encode(["ACGTU"], "ACGT")[0], seq_format=seq_format)
    with pytest.raises(ValueError, match="invalid characters.*u"):
        contig.get_nucleotide_seq("ACGT")

    contig = model.Contig(seq=encode(["ACGT"], "ACGTU")[0], seq_format=seq_format)
    with pytest.raises(ValueError, match="invalid characters.*u"):
        contig.get_nucleotide_seq("ACGTU")


def test_reference_sequence_gaps_are_filtered_before_decoding() -> None:
    encoded = encode_jdna(["ACGTR"], "ACGT")[0]
    contig = model.Contig(
        seq=encoded, seq_format=model.enum.SeqFormat.JDNA_REF_BASED_B64
    )
    assert contig.get_nucleotide_seq("AC-GT") == "acgtr"


@pytest.mark.parametrize("value", ["not base64!", "é", "YWJj"])
def test_dna_compact_rejects_malformed_frames(value: str) -> None:
    with pytest.raises(ValidationError):
        model.Contig(seq=value, seq_format=model.enum.SeqFormat.DNA_COMPACT_B64)


def test_dna_compact_rejects_wrong_length_hash_and_reference_mode() -> None:
    encoded, encoded_ref_seq = (
        encode_dna_compact(["ACGT"])[0],
        encode_dna_compact(["ACGT"], ref_seq="ACGT")[0],
    )
    with pytest.raises(ValidationError):
        model.Contig(
            seq=encoded, seq_format=model.enum.SeqFormat.DNA_COMPACT_B64, length=3
        )
    with pytest.raises(ValidationError, match="does not match computed sequence hash"):
        model.Contig(
            seq=encoded, seq_format=model.enum.SeqFormat.DNA_COMPACT_B64, id=uuid4()
        )
    with pytest.raises(ValidationError, match="reference"):
        model.Contig(
            seq=encoded_ref_seq,
            seq_format=model.enum.SeqFormat.DNA_COMPACT_B64,
        )


def test_dna_compact_rejects_corrupted_frame() -> None:
    frame = bytearray(DnaCompactSeqCodec.encode_many(["ACGT"])[0])
    frame[-1] ^= 1
    encoded_frame = base64.b64encode(frame).decode("ascii")

    with pytest.raises(ValidationError, match="checksum"):
        model.Contig(
            seq=encoded_frame,
            seq_format=model.enum.SeqFormat.DNA_COMPACT_B64,
        )


def test_reference_based_dna_compact_defers_validation_until_decoding() -> None:
    ref_seq = "ACGTRYS"
    seq = "ACGTN"
    encoded_seq = encode_dna_compact([seq], ref_seq)[0]
    contig = model.Contig(
        seq=encoded_seq, seq_format=model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64
    )
    assert contig.get_ref_seq_id() == model.BaseSeq.get_seq_hash(ref_seq.lower())
    assert contig.id == model.BaseSeq.get_seq_hash(seq.lower())
    assert contig.length == len(seq)
    assert contig.get_nucleotide_seq(ref_seq) == seq.lower()
    assert contig.get_nucleotide_seq(ref_seq_str=ref_seq) == seq.lower()
    with pytest.raises(ValueError, match="[Rr]eference"):
        contig.get_nucleotide_seq()
    with pytest.raises(ValueError, match="reference"):
        contig.get_nucleotide_seq("ACGT")


def test_sequence_format_codec_map_is_class_metadata() -> None:
    codecs = model.BaseSeq.SEQ_FORMAT_CODEC_MAP
    assert set(codecs) == set(model.enum.SeqFormat)
    assert codecs[model.enum.SeqFormat.DNA_COMPACT_B64] is DnaCompactSeqCodec
    assert codecs[model.enum.SeqFormat.STR_DNA_GZB64] is GzipSeqCodec
    assert codecs[model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64] is GzipSeqCodec
    assert codecs[model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64] is DnaCompactSeqCodec
    assert codecs[model.enum.SeqFormat.JDNA_REF_BASED_B64] is JdnaSeqCodec
    assert all(
        codec is None
        for seq_format, codec in codecs.items()
        if seq_format
        not in {
            model.enum.SeqFormat.DNA_COMPACT_B64,
            model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            model.enum.SeqFormat.STR_DNA_GZB64,
            model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64,
            model.enum.SeqFormat.JDNA_REF_BASED_B64,
        }
    )
    assert "SEQ_FORMAT_CODEC_MAP" not in model.BaseSeq.model_fields
    assert "SEQ_FORMAT_CODEC_MAP" not in model.Contig(seq="acgt").model_dump()


def test_reference_metadata_uses_sequence_codec_map(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seq_format = model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64
    encoded = encode_jdna(["ACGTA"], "ACGTACGT")[0]
    monkeypatch.setitem(model.BaseSeq.SEQ_FORMAT_CODEC_MAP, seq_format, JdnaSeqCodec)

    contig = model.Contig(seq=encoded, seq_format=seq_format)
    assert contig.length == 5
    assert contig.get_ref_seq_id() == model.BaseSeq.get_seq_hash("acgtacgt")

    monkeypatch.setitem(model.BaseSeq.SEQ_FORMAT_CODEC_MAP, seq_format, None)
    with pytest.raises(ValidationError, match="No sequence codec"):
        model.Contig(seq=encoded, seq_format=seq_format)


def test_reference_based_dna_compact_rejects_wrong_mode_and_metadata() -> None:
    plain = encode_dna_compact(["ACGT"])[0]
    encoded = encode_dna_compact(["ACGT"], "ACGT")[0]
    with pytest.raises(ValidationError, match="reference"):
        model.Contig(
            seq=plain, seq_format=model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64
        )
    with pytest.raises(ValidationError):
        model.Contig(
            seq=encoded,
            seq_format=model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            length=3,
        )
    with pytest.raises(ValidationError, match="does not match"):
        model.Contig(
            seq=encoded,
            seq_format=model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
            id=uuid4(),
        )


def test_reference_based_dna_compact_rejects_non_base64_characters() -> None:
    encoded = encode_dna_compact(["ACGT"], "ACGT")[0]
    with pytest.raises(ValidationError, match="base64"):
        model.Contig(
            seq=encoded + "!",
            seq_format=model.enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
        )


def test_reference_based_jdna_validates_metadata_and_decodes() -> None:
    reference = "ACGTRYS"
    sequence = "ACGTN"
    encoded = encode_jdna([sequence], reference)[0]
    contig = model.Contig(
        seq=encoded, seq_format=model.enum.SeqFormat.JDNA_REF_BASED_B64
    )
    assert contig.get_ref_seq_id() == model.BaseSeq.get_seq_hash(reference.lower())
    assert contig.id == model.BaseSeq.get_seq_hash(sequence.lower())
    assert contig.length == len(sequence)
    assert contig.get_nucleotide_seq(reference) == sequence.lower()
    with pytest.raises(ValueError, match="[Rr]eference"):
        contig.get_nucleotide_seq("acgt")
    with pytest.raises(ValidationError):
        model.Contig(
            seq=encoded + "!", seq_format=model.enum.SeqFormat.JDNA_REF_BASED_B64
        )
    with pytest.raises(ValidationError):
        model.Contig(
            seq=encoded, seq_format=model.enum.SeqFormat.JDNA_REF_BASED_B64, length=3
        )
    frame = bytearray(JdnaSeqCodec.encode_many([sequence], reference)[0])
    frame[22] ^= 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()
    corrupted = model.Contig(
        seq=base64.b64encode(frame).decode("ascii"),
        seq_format=model.enum.SeqFormat.JDNA_REF_BASED_B64,
    )
    with pytest.raises(ValueError, match="digest"):
        corrupted.get_nucleotide_seq(reference)


def test_content_mixin_converts_and_serializes_format() -> None:
    content = _ContentMixinProbe(
        format=2,
        content_hash=uuid4(),
        content="payload",
    )

    assert content.format == model.enum.SeqFormat.STR_DNA
    assert content.model_dump()["format"] == model.enum.SeqFormat.STR_DNA.value
    with pytest.raises(NotImplementedError, match="must be implemented"):
        ContentMixin._validate_content(content)


"""
Unit tests for IDSDB ETL model classes.

Tests the Identifier, AlleleForUpload, AlleleProfileForUpload,
and SampleBatchForUpload models with various validation scenarios.
"""


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelBaseSeq:
    """Test cases for BaseSeq model validation and functionality."""

    @staticmethod
    def _get_valid_dna_sequence() -> str:
        """Return a valid DNA sequence for testing."""
        return "ATCGATCGATCG"

    @staticmethod
    def _get_invalid_dna_sequence() -> str:
        """Return an invalid DNA sequence for testing."""
        return "ATCGXYZ123"

    @staticmethod
    def _compute_expected_hash(sequence: str) -> UUID:
        """Compute the expected sequence hash for a given sequence."""
        normalized_seq = sequence.lower()
        return UUID(hashlib.sha256(normalized_seq.encode("ascii")).digest()[:16].hex())

    def test_valid_sequence_creation(self) -> None:
        """Test creating BaseSeq with valid DNA sequence."""
        seq = "ATCGATCG"
        base_seq = model.BaseSeq(seq=seq)
        assert base_seq.seq == seq.lower()
        assert base_seq.length == len(seq)
        assert base_seq.seq_format == model.enum.SeqFormat.STR_DNA
        assert base_seq.id is not None

    def test_sequence_normalization(self) -> None:
        """Test that DNA sequences are normalized to lowercase."""
        seq = "ATCGATCG"
        base_seq = model.BaseSeq(seq=seq)
        assert base_seq.seq == seq.lower()

    def test_automatic_length_calculation(self) -> None:
        """Test that length is automatically calculated when set to 0."""
        seq = self._get_valid_dna_sequence()
        base_seq = model.BaseSeq(seq=seq, length=0)
        assert base_seq.length == len(seq)

    def test_explicit_length_validation(self) -> None:
        """Test that explicit length must match sequence length."""
        seq = self._get_valid_dna_sequence()
        # Valid matching length
        base_seq = model.BaseSeq(seq=seq, length=len(seq))
        assert base_seq.length == len(seq)

        # Invalid mismatched length
        with pytest.raises(
            ValidationError, match="Provided length does not match computed length"
        ):
            model.BaseSeq(seq=seq, length=len(seq) + 1)

    def test_hash_calculation(self) -> None:
        """Test that sequence hash is correctly calculated."""
        seq = self._get_valid_dna_sequence()
        base_seq = model.BaseSeq(seq=seq)
        expected_hash = self._compute_expected_hash(seq)
        assert base_seq.id == expected_hash

    def test_explicit_hash_validation(self) -> None:
        """Test that explicit hash must match computed hash."""
        seq = self._get_valid_dna_sequence()
        expected_hash = self._compute_expected_hash(seq)

        # Valid matching hash
        base_seq = model.BaseSeq(seq=seq, id=expected_hash)
        assert base_seq.id == expected_hash

        # Invalid mismatched hash
        with pytest.raises(
            ValidationError, match="does not match computed sequence hash"
        ):
            model.BaseSeq(seq=seq, id=uuid4())

    def test_invalid_dna_characters(self) -> None:
        """Test that invalid DNA characters raise ValidationError."""
        invalid_seq = self._get_invalid_dna_sequence()
        with pytest.raises(ValidationError, match="invalid characters"):
            model.BaseSeq(seq=invalid_seq)

    def test_ambiguous_dna_characters(self) -> None:
        """Test that ambiguous IUPAC DNA characters are allowed."""
        seq_with_ambiguous = "ATCGRYSWKMBDHVN"
        base_seq = model.BaseSeq(seq=seq_with_ambiguous)
        assert base_seq.seq == seq_with_ambiguous.lower()
        assert base_seq.length == len(seq_with_ambiguous)

    def test_empty_sequence_error(self) -> None:
        """Test that empty sequence raises appropriate error."""
        with pytest.raises(
            ValidationError, match="Unable to calculate sequence length"
        ):
            model.BaseSeq(seq="", length=0)

    def test_seq_format_serialization(self) -> None:
        """Test that seq_format is properly serialized."""
        seq = self._get_valid_dna_sequence()
        base_seq = model.BaseSeq(seq=seq)
        serialized = base_seq.model_dump()
        assert serialized["seq_format"] == 2

    def test_different_seq_formats(self) -> None:
        """Test handling of different sequence formats."""
        seq = self._get_valid_dna_sequence()
        # Test with explicit format
        base_seq = model.BaseSeq(seq=seq, seq_format=model.enum.SeqFormat.STR_DNA)
        assert base_seq.seq_format == model.enum.SeqFormat.STR_DNA

        # Test with hash only format (should rely on provided hash)
        custom_hash = uuid4()
        with pytest.raises(
            ValidationError, match="Unable to calculate sequence length"
        ):
            model.BaseSeq(
                seq="custom_format_seq",
                seq_format=model.enum.SeqFormat.HASH_ONLY,
                id=custom_hash,
            )

    def test_hash_only_sequence_with_length(self) -> None:
        """HASH_ONLY format accepts a sequence when length is provided."""
        custom_hash = uuid4()
        base_seq = model.BaseSeq(
            seq="opaque_data",
            seq_format=model.enum.SeqFormat.HASH_ONLY,
            length=42,
            id=custom_hash,
        )
        assert base_seq.id == custom_hash
        assert base_seq.length == 42
        assert base_seq.seq_format == model.enum.SeqFormat.HASH_ONLY
        assert base_seq.seq == "opaque_data"
        with pytest.raises(
            ValueError, match="Cannot retrieve nucleotide sequence for HASH_ONLY format"
        ):
            base_seq.get_nucleotide_seq()

        with pytest.raises(ValidationError, match="Unable to calculate sequence hash"):
            model.BaseSeq(
                seq="opaque_data",
                seq_format=model.enum.SeqFormat.HASH_ONLY,
                length=42,
            )

    def test_nextclade_sequence_metadata_uses_alignment_bounds_and_hash(self) -> None:
        sequence_hash = uuid4()
        base_seq = model.BaseSeq(
            seq=_nextclade_sequence(),
            seq_format=model.enum.SeqFormat.NEXTCLADE,
            id=sequence_hash,
        )

        assert base_seq.length == 8
        assert base_seq.id == sequence_hash

    @pytest.mark.parametrize(
        ("sequence", "sequence_hash", "message"),
        [
            ("{}", uuid4(), "Missing required NextClade sequence fields"),
            (
                _nextclade_sequence(alignment_start=3, alignment_end=2),
                uuid4(),
                "alignment_end must be greater than or equal to alignment_start",
            ),
            (
                _nextclade_sequence(),
                None,
                "Unable to calculate sequence hash",
            ),
        ],
        ids=["missing-required-keys", "invalid-alignment", "missing-hash"],
    )
    def test_nextclade_sequence_metadata_rejects_invalid_values(
        self, sequence: str, sequence_hash: UUID | None, message: str
    ) -> None:
        with pytest.raises(ValidationError, match=message):
            model.BaseSeq(
                seq=sequence,
                seq_format=model.enum.SeqFormat.NEXTCLADE,
                id=sequence_hash,
            )

    def test_nextclade_nucleotide_reconstruction_checks_reference_and_positions(
        self,
    ) -> None:
        sequence_hash = uuid4()
        missing_reference = model.BaseSeq(
            seq=_nextclade_sequence(substitutions=[{"pos": 1, "alt": "T"}]),
            seq_format=model.enum.SeqFormat.NEXTCLADE,
            id=sequence_hash,
        )
        with pytest.raises(
            ValueError, match="Reference sequence string must be provided"
        ):
            missing_reference.get_nucleotide_seq()

        out_of_bounds = model.BaseSeq(
            seq=_nextclade_sequence(substitutions=[{"pos": 9, "alt": "T"}]),
            seq_format=model.enum.SeqFormat.NEXTCLADE,
            id=sequence_hash,
        )
        with pytest.raises(ValueError, match="out of bounds"):
            out_of_bounds.get_nucleotide_seq("ACGT")

        supported_substitution = model.BaseSeq(
            seq=_nextclade_sequence(substitutions=[{"pos": 2, "alt": "T"}]),
            seq_format=model.enum.SeqFormat.NEXTCLADE,
            id=sequence_hash,
        )
        with pytest.raises(NotImplementedError, match="Handling of insertions"):
            supported_substitution.get_nucleotide_seq("ACGT")

    @pytest.mark.parametrize(
        ("seq_format", "expected_alphabet"),
        [
            (model.enum.SeqFormat.STR_DNA_INCL_GAP, "acgtn"),
            (model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64, "acgtn"),
        ],
    )
    def test_gap_inclusive_sequence_validation(
        self, seq_format: model.enum.SeqFormat, expected_alphabet: str
    ) -> None:
        """Filter gaps before validating and hashing DNA representations."""
        sequence = "AT-GN"
        stored_sequence = (
            encode_ascii_as_gzip_base64(sequence)
            if seq_format == model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64
            else sequence
        )
        base_seq = model.BaseSeq(seq=stored_sequence, seq_format=seq_format)

        assert base_seq.get_nucleotide_seq() == "atgn"
        assert base_seq.length == 4
        assert base_seq.id == self._compute_expected_hash("atgn")
        if seq_format == model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64:
            assert base_seq.seq != sequence.lower()
        else:
            assert set(base_seq.seq) <= set(expected_alphabet)

        invalid_sequence = (
            encode_ascii_as_gzip_base64("AT-X")
            if seq_format == model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64
            else "AT-X"
        )
        with pytest.raises(ValidationError, match="invalid .*characters"):
            model.BaseSeq(seq=invalid_sequence, seq_format=seq_format)

    @pytest.mark.parametrize(
        "seq_format",
        [
            model.enum.SeqFormat.STR_DNA_GZB64,
            model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64,
        ],
    )
    def test_gzip_base64_sequence_round_trip(
        self, seq_format: model.enum.SeqFormat
    ) -> None:
        """Test gzip+base64 storage while exposing the decoded DNA sequence."""
        sequence = "ATCGATCG"
        if seq_format == model.enum.SeqFormat.STR_DNA_INCL_GAP_GZB64:
            sequence = "AT-CGATCG"

        base_seq = model.BaseSeq(
            seq=encode_ascii_as_gzip_base64(sequence), seq_format=seq_format
        )

        assert base_seq.seq != sequence.lower()
        normalized = sequence.lower().replace("-", "")
        assert base_seq.get_nucleotide_seq() == normalized
        assert base_seq.length == len(normalized)
        assert base_seq.id == self._compute_expected_hash(normalized)

    # def test_gzip_base64_rejects_malformed_storage(self) -> None:
    #     """Reject compressed sequence data that is not valid gzip+base64."""
    #     with pytest.raises(ValidationError, match="valid gzip\+base64"):
    #         model.BaseSeq(
    #             seq="not-valid-gzip-base64",
    #             seq_format=model.enum.SeqFormat.STR_DNA_GZB64,
    #         )

    @pytest.mark.parametrize(
        ("seq_format", "sequence"),
        [
            ("STR_DNA_GZB64", "ATCGATCG"),
            ("STR_DNA_INCL_GAP_GZB64", "AT-CGATCG"),
        ],
    )
    def test_gzip_base64_accepts_plain_sequence(
        self, seq_format: str, sequence: str
    ) -> None:
        """Encode a plain nucleotide string when compressed storage is requested."""
        base_seq = model.BaseSeq(seq=sequence, seq_format=seq_format)  # type: ignore[arg-type]

        normalized = sequence.lower().replace("-", "")
        assert base_seq.seq == encode_ascii_as_gzip_base64(normalized)
        assert base_seq.get_nucleotide_seq() == normalized

    def test_gapless_dna_filters_alignment_gap(self) -> None:
        """Remove alignment gaps in the plain gapless format as well."""
        seq = model.BaseSeq(seq="AT-CG", seq_format=model.enum.SeqFormat.STR_DNA)
        assert seq.seq == "atcg"
        assert seq.length == 4
        assert seq.id == self._compute_expected_hash("atcg")


class TestQualityMixinQcReport:
    """Test cases for the qc_report field of QualityMixin."""

    REPORT = {"coverage": 31.5, "flags": ["low_depth"], "nested": {"ok": True}}

    def test_quality_defaults_precedence_sort_key_and_serialization(self) -> None:
        pending = model.Contig(
            seq="ATCG",
            qc_result_machine=None,
            qc_result_human=None,
            qc_score=None,
        )
        assert pending.qc_result == model.enum.QualityControlResult.PENDING
        assert pending.model_dump()["qc_result_machine"] == (
            model.enum.QualityControlResult.PENDING.value
        )
        assert QualityMixin.get_sort_key(pending) == (
            model.enum.QualityControlResult.PENDING.value,
            float("-inf"),
        )

        manually_reviewed = model.Contig(
            seq="ATCG",
            qc_result_machine=model.enum.QualityControlResult.FAIL,
            qc_result_human=model.enum.QualityControlResult.PASS,
            qc_score=0.75,
        )
        assert manually_reviewed.qc_result == model.enum.QualityControlResult.PASS
        assert QualityMixin.get_sort_key(manually_reviewed) == (
            model.enum.QualityControlResult.PASS.value,
            0.75,
        )

    @pytest.mark.parametrize(
        "value", [REPORT, json.dumps(REPORT), None], ids=["object", "string", "none"]
    )
    def test_accepts_object_or_json_string(self, value: Any) -> None:
        """Test that qc_report accepts a JSON object or its string form."""
        contig = model.Contig(seq="ATCGATCG", qc_report=value)
        expected = json.loads(value) if isinstance(value, str) else value
        assert contig.qc_report == expected

    def test_model_dump_json_round_trip(self) -> None:
        """Test that a dumped model can be validated again unchanged."""
        contig = model.Contig(seq="ATCGATCG", qc_report=self.REPORT)
        dumped = contig.model_dump_json()
        assert json.loads(dumped)["qc_report"] == self.REPORT
        restored = model.Contig.model_validate_json(dumped)
        assert restored.qc_report == self.REPORT

    def test_rejects_invalid_json_string(self) -> None:
        """Test that a string that is not valid JSON is rejected."""
        with pytest.raises(ValidationError):
            model.Contig(seq="ATCGATCG", qc_report="{not json")
