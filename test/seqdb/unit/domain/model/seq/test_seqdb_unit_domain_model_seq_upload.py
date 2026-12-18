"""
Unit tests for IDSDB ETL model classes.

Tests the Identifier, AlleleForUpload, AlleleProfileForUpload,
ProtocolForUpload and SampleBatchForUpload models with various validation
scenarios.
"""

import base64
import gzip
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.organization import IdentifierForUpload
from gen_epix.commondb.domain.model.upload import (
    UploadResult,
    UploadResultWithIdentifiers,
)
from gen_epix.etl.model import Result
from gen_epix.seqdb.domain import model
from gen_epix.seqdb.domain.model.seq.upload import (
    SampleBatchUploadResult,
    SampleUploadResult,
)


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelAlleleForUpload:
    def test_valid_with_locus_id(self) -> None:
        """Test valid AlleleForUpload with locus_id."""
        locus_id = uuid4()
        allele = model.AlleleForUpload(locus_id=locus_id, seq="ATCG")
        assert allele.locus_id == locus_id

    def test_inheritance_from_seqdb_allele(self) -> None:
        """Test that AlleleForUpload inherits seqdb.Allele properties."""
        allele = model.AlleleForUpload(seq="ATCG", length=4)
        assert allele.seq == "atcg"  # seq is normalized to lowercase
        assert allele.length == 4

    def test_id_equals_hash(self) -> None:
        """Test that id must equal seq_hash when both are provided."""
        # This should work - providing matching id and seq_hash

        sequence = "ATCG"
        expected_hash = UUID(
            hashlib.sha256(sequence.lower().encode("ascii")).digest()[:16].hex()
        )

        allele = model.AlleleForUpload(seq=sequence, id=expected_hash)
        assert allele.id == expected_hash

    def test_invalid_id_mismatches_hash(self) -> None:
        """Test ValidationError when id doesn't match computed seq_hash."""
        with pytest.raises(ValidationError):
            model.AlleleForUpload(
                seq="ATCG",
                id=uuid4(),  # Random id that won't match computed seq_hash
            )


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelSeqForUpload:
    """Test cases for SeqForUpload model functionality and upload-specific features."""

    @staticmethod
    def _create_sample_seq_for_upload(**kwargs: Any) -> model.SeqForUpload:
        """Create a sample SeqForUpload with default values and optional overrides."""
        defaults = {
            "sample_id": uuid4(),
            "code": f"seq_upload_{uuid4().hex[:8]}",
            "contigs": [model.Contig(seq="ATCGATCG")],
            "protocol_id": uuid4(),  # Required: either protocol_id or protocol_code
        }
        defaults.update(kwargs)
        return model.SeqForUpload(**defaults)  # type: ignore[arg-type]

    def test_seq_for_upload_creation(self) -> None:
        """Test creating SeqForUpload with basic fields."""
        sample_id = uuid4()
        code = "test_seq_upload"
        seq_upload = model.SeqForUpload(
            sample_id=sample_id,
            code=code,  # type: ignore[call-arg]
            contigs=[model.Contig(seq="ATCGATCG")],
            protocol_code="TEST_PROTOCOL",  # Required: either protocol_id or protocol_code
        )
        assert seq_upload.sample_id == sample_id
        assert seq_upload.code == code
        assert seq_upload.is_available

    def test_inheritance_from_seq(self) -> None:
        """Test that SeqForUpload inherits all Seq properties."""
        contigs = [model.Contig(seq="ATCGATCG"), model.Contig(seq="GCTAGCTA")]
        seq_upload = self._create_sample_seq_for_upload(contigs=contigs)

        # Should inherit Seq functionality
        assert len(seq_upload.contigs) == 2
        assert seq_upload.is_available
        assert seq_upload.min_contig_length == 8
        assert seq_upload.max_contig_length == 8

    def test_sample_id_with_null_id(self) -> None:
        """Test SeqForUpload with NULL_ID for sample_id."""
        seq_upload = model.SeqForUpload(
            sample_id=NULL_ID,
            code="test_seq",  # type: ignore[call-arg]
            contigs=[model.Contig(seq="ATCGATCG")],
            protocol_code="TEST_PROTOCOL",  # Required: either protocol_id or protocol_code
        )
        assert seq_upload.sample_id == NULL_ID

    def test_sample_id_serialization(self) -> None:
        """Test that sample_id serialization handles NULL_ID correctly."""
        # Test with valid UUID
        sample_id = uuid4()
        seq_upload = self._create_sample_seq_for_upload(sample_id=sample_id)
        # Note: model_dump may fail due to contigs serialization, but we can test the field directly
        assert seq_upload.sample_id == sample_id

        # Test with NULL_ID
        seq_upload_null = self._create_sample_seq_for_upload(sample_id=NULL_ID)
        assert seq_upload_null.sample_id == NULL_ID

        # Test that the field serializer works during JSON serialization
        # The field serializer is now handled by BatchForUpload base class
        json_data = seq_upload_null.model_dump_json()
        import json

        parsed_data = json.loads(json_data)
        assert parsed_data["sample_id"] == str(NULL_ID)

    def test_upload_specific_fields(self) -> None:
        """Test upload-specific field handling."""
        seq_upload = self._create_sample_seq_for_upload(sample_id=NULL_ID)

        # Should still inherit all Seq functionality
        assert seq_upload.code is not None
        assert isinstance(seq_upload.contigs, list)

        # Upload-specific behavior
        assert seq_upload.sample_id == NULL_ID

    def test_json_serialization(self) -> None:
        """Test JSON serialization structure of SeqForUpload."""
        seq_upload = self._create_sample_seq_for_upload()

        # Test that the model has the expected fields
        assert seq_upload.sample_id is not None
        assert seq_upload.code is not None
        assert seq_upload.contigs is not None
        assert seq_upload.is_available

        # Test actual JSON serialization
        json_str = seq_upload.model_dump_json()
        data = json.loads(json_str)

        # Verify structure
        assert "sample_id" in data
        assert "code" in data
        assert "contigs" in data

        # Contigs are serialized as a JSON string, so parse it
        contigs_str = data["contigs"]
        assert isinstance(contigs_str, str)
        contigs_data = json.loads(contigs_str)
        assert isinstance(contigs_data, list)
        assert len(contigs_data) > 0

        # Verify that each contig has the expected fields including properly serialized UUID
        contig = contigs_data[0]
        assert "id" in contig
        assert "seq" in contig
        assert "seq_format" in contig
        assert "length" in contig
        assert isinstance(contig["id"], str)  # UUID should be serialized as string

    def test_quality_fields_inheritance(self) -> None:
        """Test that quality fields are properly inherited."""
        qc_score = 0.85
        qc_result = model.enum.QualityControlResult.WARN

        seq_upload = self._create_sample_seq_for_upload(
            qc_score=qc_score, qc_result_machine=qc_result
        )

        assert seq_upload.qc_score == qc_score
        assert seq_upload.qc_result == qc_result

    def test_optional_relationships(self) -> None:
        """Test optional relationship fields in upload context."""
        file_id = uuid4()
        protocol_id = uuid4()

        seq_upload = self._create_sample_seq_for_upload(
            file_id=file_id,
            file_format=model.enum.SeqFileFormat.FASTA,
            protocol_id=protocol_id,
        )

        assert seq_upload.file_id == file_id
        assert seq_upload.file_format == model.enum.SeqFileFormat.FASTA
        assert seq_upload.protocol_id == protocol_id

    def test_contig_validation_inheritance(self) -> None:
        """Test that contig validation is inherited from Seq."""
        # Valid contigs should work
        valid_contigs = [model.Contig(seq="ATCGATCG")]
        seq_upload = self._create_sample_seq_for_upload(contigs=valid_contigs)
        assert len(seq_upload.contigs) == 1

        # Empty contigs should result in not available
        empty_seq_upload = self._create_sample_seq_for_upload(contigs=[])
        assert not empty_seq_upload.is_available

    def test_assembly_protocol_id_validation(self) -> None:
        """Test that assembly_protocol_id is properly validated."""
        protocol_id = uuid4()
        seq_upload = self._create_sample_seq_for_upload(
            protocol_id=protocol_id,
            protocol_code=None,  # Override default to test only ID
        )
        assert seq_upload.protocol_id == protocol_id
        assert seq_upload.protocol_code is None

    def test_assembly_protocol_code_validation(self) -> None:
        """Test that assembly_protocol_code is properly validated."""
        protocol_code = "TEST_ASSEMBLY_PROTOCOL"
        seq_upload = self._create_sample_seq_for_upload(
            protocol_code=protocol_code,
            protocol_id=NULL_ID,  # Override default to test only code
        )
        assert seq_upload.protocol_code == protocol_code
        assert seq_upload.protocol_id == NULL_ID

    def test_assembly_protocol_both_provided(self) -> None:
        """Test that both assembly_protocol_id and assembly_protocol_code can be provided."""
        protocol_id = uuid4()
        protocol_code = "TEST_ASSEMBLY_PROTOCOL"
        seq_upload = self._create_sample_seq_for_upload(
            protocol_id=protocol_id,
            protocol_code=protocol_code,
        )
        assert seq_upload.protocol_id == protocol_id
        assert seq_upload.protocol_code == protocol_code

    def test_assembly_protocol_validation_failure(self) -> None:
        """Test that validation fails when neither assembly_protocol_id nor assembly_protocol_code is provided."""
        with pytest.raises(ValueError) as context:
            model.SeqForUpload(
                sample_id=uuid4(),
                contigs=[model.Contig(seq="ATCGATCG")],
                protocol_id=NULL_ID,  # Not provided
                protocol_code=None,  # Not provided
            )

        assert "Either protocol_code or protocol_id must be provided" in str(
            context.value
        )


@pytest.mark.scenario_ids("TC-RBAC-04-11", "TC-SEC-31-01")
class TestModelSeqProfileForUpload:
    def test_json_serialization(self) -> None:
        """Test JSON serialization of AlleleProfileForUpload."""
        allele_id1, allele_id2 = uuid4(), uuid4()
        allele_ids: list[UUID | None] = [allele_id1, allele_id2]
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=base64.b64encode(
                b"".join(NULL_ID.bytes if x is None else x.bytes for x in allele_ids)
            ).decode("ascii"),
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )
        json_str = allele_profile.model_dump_json()
        data = json.loads(json_str)
        assert data["protocol_code"] == "PROTOCOL123"
        # The stored profile uses sorted allele IDs
        assert data["content"] == base64.b64encode(
            b"".join(NULL_ID.bytes if x is None else x.bytes for x in allele_ids)
        ).decode("ascii")
        # n_loci is not a direct field; compute via helper
        assert allele_profile.get_n_loci() == 2
        assert data["content_hash"] == str(
            model.SeqProfile.get_allele_profile_hash(allele_ids)
        )

    def test_valid_with_protocol_code_and_locus_set_code(self) -> None:
        """Test valid AlleleProfileForUpload with codes."""
        allele_id1, allele_id2 = uuid4(), uuid4()
        # Sort allele IDs to match hash calculation
        allele_ids: list[UUID | None] = [allele_id1, allele_id2]
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=base64.b64encode(
                b"".join(NULL_ID.bytes if x is None else x.bytes for x in allele_ids)
            ).decode("ascii"),
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )
        assert allele_profile.protocol_code == "PROTOCOL123"
        # locus_set fields removed in refactor; protocol_id falls back to NULL_ID
        assert allele_profile.protocol_id == NULL_ID

    def test_valid_with_protocol_id_and_locus_set_id(self) -> None:
        """Test valid AlleleProfileForUpload with IDs."""
        protocol_id = uuid4()
        allele_id1, allele_id2 = uuid4(), uuid4()
        # Sort allele IDs to match hash calculation
        allele_ids: list[UUID | None] = [allele_id1, allele_id2]
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_id=protocol_id,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=base64.b64encode(
                b"".join(NULL_ID.bytes if x is None else x.bytes for x in allele_ids)
            ).decode("ascii"),
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )
        assert allele_profile.protocol_id == protocol_id
        # locus_set_id removed from SeqProfileForUpload in refactor
        # assert allele_profile.locus_set_id is None
        assert allele_profile.protocol_code is None
        # assert allele_profile.locus_set_code is None
        assert allele_profile.allele_ids is None
        assert allele_profile.locus_allele_id_map is None

    def test_valid_with_alleles(self) -> None:
        """Test valid AlleleProfileForUpload with allele_ids."""
        allele_ids: list[UUID | None] = [
            uuid4(),
            uuid4(),
        ]
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_code_map_code="MAP123",
            allele_ids=allele_ids,
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )
        # content should be generated from allele_ids
        assert (
            allele_profile.content
            == model.SeqProfile.get_ordered_allele_ids_representation(allele_ids)
        )
        assert len(allele_profile.allele_ids or []) == 2
        assert allele_profile.locus_allele_id_map is None

    def test_valid_with_locus_allele_id_map(self) -> None:
        """Test valid AlleleProfileForUpload with locus_allele_id_map."""
        locus_allele_id_map = {"locus1": uuid4(), "locus2": uuid4()}
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_code_map_code="MAP123",
            locus_allele_id_map=locus_allele_id_map,
            content_hash=model.SeqProfile.get_allele_profile_hash(
                list(locus_allele_id_map.values())
            ),
        )
        assert allele_profile.content == ""
        assert allele_profile.allele_ids is None
        assert allele_profile.locus_allele_id_map == locus_allele_id_map

    def test_valid_with_locus_code_map_when_needed(self) -> None:
        """Test valid AlleleProfileForUpload with locus_code_map when using allele_ids."""
        allele_ids: list[UUID | None] = [uuid4()]
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_code_map_code="MAP123",
            allele_ids=allele_ids,
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )
        assert allele_profile.locus_code_map_code == "MAP123"
        assert len(allele_profile.allele_ids or []) == 1
        assert allele_profile.locus_allele_id_map is None

    def test_invalid_missing_protocol_fields(self) -> None:
        """Test ValidationError when both protocol fields are missing."""
        with pytest.raises(ValidationError):
            allele_id = uuid4()
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                seq_profile_type=model.enum.SeqProfileType.ALLELE,
                format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
                content=base64.b64encode(allele_id.bytes).decode("ascii"),
                content_hash=model.SeqProfile.get_allele_profile_hash([allele_id]),
            )

    def test_invalid_missing_locus_set_fields(self) -> None:
        """Test ValidationError when both locus_set fields are missing."""
        # locus_set fields removed in refactor; providing protocol_code and content should be valid
        allele_id = uuid4()
        allele_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=base64.b64encode(allele_id.bytes).decode("ascii"),
            content_hash=model.SeqProfile.get_allele_profile_hash([allele_id]),
        )
        assert allele_profile.protocol_code == "PROTOCOL123"

    def test_invalid_missing_allele_data(self) -> None:
        """Test ValidationError when all allele data fields are missing."""
        with pytest.raises(ValidationError):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL123",
                seq_profile_type=model.enum.SeqProfileType.ALLELE,
                format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            )

    def test_invalid_missing_locus_code_map_when_needed(self) -> None:
        """Test ValidationError when locus_code_map is missing but alleles have locus_code."""
        locus_allele_id_map: dict[str, UUID] = {"locus1": uuid4()}
        with pytest.raises(ValidationError):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL123",
                seq_profile_type=model.enum.SeqProfileType.ALLELE,
                format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
                locus_allele_id_map=locus_allele_id_map,
            )

    def test_valid_without_locus_code_map_when_not_needed(self) -> None:
        """Test valid AlleleProfileForUpload without locus_code_map when using allele_ids."""
        # Test using allele_ids to avoid locus_code_map requirement
        allele_id1, allele_id2 = uuid4(), uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id1, allele_id2]
        )
        assert allele_profile.locus_code_map_code is None
        assert allele_profile.locus_code_map_id == None
        assert allele_profile.allele_ids is None

    def test_quality_mixin_inheritance(self) -> None:
        """Test that AlleleProfileForUpload inherits QualityMixin properties."""
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id], qc_score=0.95
        )
        assert allele_profile.qc_score == 0.95

    @pytest.mark.parametrize(
        ("field_names", "expected"),
        [
            (("content",), "content"),
            (("content", "allele_ids"), "content or allele_ids"),
            (
                ("content", "allele_ids", "locus_allele_id_map"),
                "content, allele_ids, or locus_allele_id_map",
            ),
        ],
        ids=["one", "two", "three"],
    )
    def test_representation_list_formatting(
        self, field_names: tuple[str, ...], expected: str
    ) -> None:
        assert model.SeqProfileForUpload._get_representation_list(field_names) == (
            expected
        )

    @pytest.mark.parametrize(
        ("profile_type", "profile_format", "fields"),
        [
            (
                model.enum.SeqProfileType.ALLELE,
                model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
                {},
            ),
            (
                model.enum.SeqProfileType.MLVA,
                model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
                {},
            ),
            (
                model.enum.SeqProfileType.SNP,
                model.enum.SeqProfileFormat.NEXTCLADE,
                {},
            ),
            (
                model.enum.SeqProfileType.KMER,
                model.enum.SeqProfileFormat.KMER_FREQUENCY_MAP,
                {},
            ),
        ],
        ids=["allele-missing", "mlva-missing", "snp-missing", "kmer-missing"],
    )
    def test_profile_requires_one_representation(
        self,
        profile_type: model.enum.SeqProfileType,
        profile_format: model.enum.SeqProfileFormat,
        fields: dict[str, Any],
    ) -> None:
        with pytest.raises(ValidationError, match="Exactly one"):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL",
                seq_profile_type=profile_type,
                format=profile_format,
                content_hash=NULL_ID,
                **fields,
            )

    @pytest.mark.parametrize(
        ("profile_type", "profile_format"),
        [
            ("MLVA", model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS),
            (
                float(model.enum.SeqProfileType.KMER),
                model.enum.SeqProfileFormat.KMER_FREQUENCY_MAP,
            ),
        ],
        ids=["enum-name", "integral-float"],
    )
    def test_missing_json_profile_representation_accepts_enum_input_forms(
        self,
        profile_type: str | float,
        profile_format: model.enum.SeqProfileFormat,
    ) -> None:
        with pytest.raises(ValidationError, match="Exactly one"):
            model.SeqProfileForUpload.model_validate(
                {
                    "protocol_code": "PROTOCOL",
                    "seq_profile_type": profile_type,
                    "format": profile_format,
                    "content_hash": NULL_ID,
                }
            )

    def test_allele_profile_rejects_conflicting_normalized_content(self) -> None:
        content_id, alternate_id = uuid4(), uuid4()
        content = model.SeqProfile.get_ordered_allele_ids_representation([content_id])
        with pytest.raises(ValidationError, match="content does not match allele_ids"):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL",
                seq_profile_type=model.enum.SeqProfileType.ALLELE,
                format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
                content=content,
                content_hash=model.SeqProfile.get_allele_profile_hash([content_id]),
                allele_ids=[alternate_id],
            )

    def test_allele_profile_accepts_matching_normalized_content(self) -> None:
        allele_ids: list[UUID | None] = [uuid4(), None]
        content = model.SeqProfile.get_ordered_allele_ids_representation(allele_ids)
        profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=content,
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
            allele_ids=allele_ids,
        )

        assert profile.content == content
        assert profile.allele_ids == allele_ids

    @pytest.mark.parametrize(
        (
            "profile_type",
            "profile_format",
            "content",
            "field_name",
            "matching",
            "different",
        ),
        [
            (
                model.enum.SeqProfileType.MLVA,
                model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
                "[2, 3]",
                "repeat_numbers",
                [2, 3],
                [2, 4],
            ),
            (
                model.enum.SeqProfileType.KMER,
                model.enum.SeqProfileFormat.KMER_FREQUENCY_MAP,
                '{"AAA": 0.25}',
                "kmer_frequency_map",
                {"AAA": 0.25},
                {"AAA": 0.5},
            ),
        ],
        ids=["mlva", "kmer"],
    )
    def test_normalized_json_profiles_accept_equivalent_content_and_reject_conflicts(
        self,
        profile_type: model.enum.SeqProfileType,
        profile_format: model.enum.SeqProfileFormat,
        content: str,
        field_name: str,
        matching: Any,
        different: Any,
    ) -> None:
        if field_name == "repeat_numbers":
            profile_hash = model.SeqProfile.get_mlva_profile_hash(matching)
            equivalent_content = " [2, 3] "
        else:
            profile_hash = model.SeqProfile.get_kmer_profile_hash(matching)
            equivalent_content = '{ "AAA" : 0.25 }'

        common: dict[str, Any] = {
            "protocol_code": "PROTOCOL",
            "seq_profile_type": profile_type,
            "format": profile_format,
            "content_hash": profile_hash,
        }
        model.SeqProfileForUpload.model_validate(
            {**common, "content": equivalent_content, field_name: matching}
        )
        with pytest.raises(ValidationError, match="content does not match"):
            model.SeqProfileForUpload.model_validate(
                {**common, "content": content, field_name: different}
            )

    def test_normalized_mlva_profile_rejects_third_representation(self) -> None:
        repeat_numbers: list[int | None] = [2, 3]
        with pytest.raises(ValidationError, match="Exactly one"):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL",
                seq_profile_type=model.enum.SeqProfileType.MLVA,
                format=model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
                content="[2, 3]",
                content_hash=model.SeqProfile.get_mlva_profile_hash(repeat_numbers),
                repeat_numbers=repeat_numbers,
                locus_repeat_number_map={"locus": 2},
                locus_code_map_code="MAP",
            )

    def test_profile_alternate_representations_reject_mismatched_hashes(self) -> None:
        allele_ids = [uuid4()]
        repeat_numbers: list[int | None] = [2, 3]
        kmer_frequency_map = {"AAA": 0.25}
        cases = [
            (
                model.enum.SeqProfileType.ALLELE,
                model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
                "allele_ids",
                allele_ids,
            ),
            (
                model.enum.SeqProfileType.MLVA,
                model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
                "repeat_numbers",
                repeat_numbers,
            ),
            (
                model.enum.SeqProfileType.KMER,
                model.enum.SeqProfileFormat.KMER_FREQUENCY_MAP,
                "kmer_frequency_map",
                kmer_frequency_map,
            ),
        ]
        for profile_type, profile_format, field_name, value in cases:
            with pytest.raises(ValidationError, match="hash does not match"):
                model.SeqProfileForUpload.model_validate(
                    {
                        "protocol_code": "PROTOCOL",
                        "seq_profile_type": profile_type,
                        "format": profile_format,
                        "content_hash": uuid4(),
                        field_name: value,
                    }
                )

    def test_mlva_map_requires_locus_code_map(self) -> None:
        with pytest.raises(
            ValidationError, match="locus_code_map_id or locus_code_map_code"
        ):
            model.SeqProfileForUpload(  # type: ignore[call-arg]
                protocol_code="PROTOCOL",
                seq_profile_type=model.enum.SeqProfileType.MLVA,
                format=model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
                content_hash=NULL_ID,
                locus_repeat_number_map={"locus": 2},
            )

        profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL",
            seq_profile_type=model.enum.SeqProfileType.MLVA,
            format=model.enum.SeqProfileFormat.ORDERED_REPEAT_NUMBERS,
            content_hash=NULL_ID,
            locus_repeat_number_map={"locus": 2},
            locus_code_map_code="MAP",
        )
        assert profile.locus_repeat_number_map == {"locus": 2}

    def test_locus_profile_upload_helper_requires_content(self) -> None:
        profile = model.SeqProfileForUpload.model_construct(content="")
        with pytest.raises(ValueError, match="content must be provided"):
            profile._validate_locus_profile_upload()

        profile.content = "locus-content"
        assert profile._validate_locus_profile_upload() is profile

    def test_snp_profile_upload_requires_content_or_aligned_sequence(self) -> None:
        profile = model.SeqProfileForUpload.model_construct(
            content="", aligned_nucleotide_seq=None
        )
        with pytest.raises(ValueError, match="content or aligned_nucleotide_seq"):
            profile._validate_snp_profile_upload()

        profile.aligned_nucleotide_seq = "ACGT"
        assert profile._validate_snp_profile_upload() is profile

        nextclade_content = json.dumps(
            {
                "substitutions": [],
                "deletions": [],
                "insertions": [],
                "missings": "",
                "non_acgtns": "",
                "alignment_start": 1,
                "alignment_end": 4,
            }
        )
        valid_profile = model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL",
            seq_profile_type=model.enum.SeqProfileType.SNP,
            format=model.enum.SeqProfileFormat.NEXTCLADE,
            content=nextclade_content,
            content_hash=NULL_ID,
        )
        assert valid_profile.content == nextclade_content

    def test_seq_classification_upload_accepts_inherited_content(self) -> None:
        classification = model.SeqClassificationForUpload.model_validate(
            {
                "protocol_code": "PROTOCOL",
                "primary_category_code": "CATEGORY",
                "format": model.enum.SeqClassificationFormat.PRIMARY_CATEGORY_ONLY,
                "content": "classification-content",
                "content_hash": NULL_ID,
            }
        )

        assert classification.content == "classification-content"

    @staticmethod
    def _get_allele_profile_for_ids(
        allele_ids: list[UUID | None], **kwargs: Any
    ) -> model.SeqProfileForUpload:
        # Sort allele IDs to match hash calculation
        allele_bytes = b"".join(
            NULL_ID.bytes if x is None else x.bytes for x in allele_ids
        )
        # Add NULL_ID bytes for any None values
        null_count = sum(x is None for x in allele_ids)
        return model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL456",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            content=base64.b64encode(allele_bytes).decode("ascii"),
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
            **kwargs,
        )


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelSampleForUpload:
    @staticmethod
    def _create_sample_seq_for_upload(**kwargs: Any) -> model.SeqForUpload:
        """Create a sample SeqForUpload with default values and optional overrides."""
        defaults = {
            "sample_id": uuid4(),
            "code": f"seq_upload_{uuid4().hex[:8]}",
            "contigs": [model.Contig(seq="ATCGATCG")],
            "protocol_id": uuid4(),  # Required: either protocol_id or protocol_code
        }
        defaults.update(kwargs)
        return model.SeqForUpload(**defaults)  # type: ignore[arg-type]

    def test_valid_with_sample_id(self) -> None:
        """Test valid SampleForUpload with sample_id."""
        sample_id = uuid4()
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        sample = model.SampleForUpload(
            id=sample_id,
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert sample.id == sample_id
        assert sample.identifiers is None

    def test_valid_with_sample_ids(self) -> None:
        """Test valid SampleForUpload with Identifiers."""

        identifier_for_upload = IdentifierForUpload(
            identifier_issuer_id=uuid4(),
            external_id="SAMPLE123",
        )
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        sample = model.SampleForUpload(  # type: ignore[call-arg]
            identifiers=[identifier_for_upload],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert sample.id is None
        assert len(sample.identifiers or []) == 1

    def test_valid_with_both_sample_identifiers(self) -> None:
        """Test valid SampleForUpload with both sample_id and sample_ids."""
        sample_id = uuid4()
        identifier_for_upload = model.IdentifierForUpload(
            identifier_issuer_code="ISSUER123", external_id="SAMPLE123"
        )
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        sample = model.SampleForUpload(  # type: ignore[call-arg]
            id=sample_id,
            identifiers=[identifier_for_upload],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert sample.id == sample_id
        assert len(sample.identifiers or []) == 1

    def test_valid_with_multiple_identifiers(self) -> None:
        """Test valid SampleForUpload with multiple identifiers."""
        identifiers_for_upload = [
            model.IdentifierForUpload(
                identifier_issuer_code="ISSUER1", external_id="SAMPLE1"
            ),
            model.IdentifierForUpload(
                identifier_issuer_code="ISSUER2", external_id="SAMPLE2"
            ),
        ]
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        sample_for_upload = model.SampleForUpload(  # type: ignore[call-arg]
            identifiers=identifiers_for_upload,
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert len(sample_for_upload.identifiers or []) == 2

    def test_valid_with_optional_fields(self) -> None:
        """Test valid SampleForUpload with optional fields."""
        data_collection_id = uuid4()
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        sample_for_upload = model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=data_collection_id),
            seq_profiles=[allele_profile],
        )
        sample: model.Sample = sample_for_upload.sample  # type: ignore[assignment]
        assert sample.created_in_data_collection_id == data_collection_id

    def test_invalid_missing_sample_identification(self) -> None:
        """Test that SampleForUpload works without sample_id or Identifiers (they are optional)."""
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        # This should not raise ValidationError since both fields are optional
        sample = model.SampleForUpload(
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert sample.id is None
        assert sample.identifiers is None

    def test_invalid_empty_sample_ids(self) -> None:
        """Test that SampleForUpload accepts empty Identifiers list."""
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )
        # This should not raise ValidationError since empty list is valid
        sample_for_upload = model.SampleForUpload(  # type: ignore[call-arg]
            identifiers=[],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )
        assert len(sample_for_upload.identifiers or []) == 0

    def test_valid_with_single_seq(self) -> None:
        """Test SampleForUpload with a single SeqForUpload."""
        sample_id = uuid4()
        seq_upload = self._create_sample_seq_for_upload(sample_id=NULL_ID)

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample = model.SampleForUpload(
            id=sample_id,
            seqs=[seq_upload],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert sample.id == sample_id
        assert len(sample.seqs or []) == 1
        assert (sample.seqs or [])[0].sample_id == NULL_ID
        assert isinstance((sample.seqs or [])[0], model.SeqForUpload)

    def test_valid_with_multiple_seqs(self) -> None:
        """Test SampleForUpload with multiple SeqForUpload instances."""
        sample_id = uuid4()
        seq1 = self._create_sample_seq_for_upload(sample_id=NULL_ID, code="seq_001")
        seq2 = self._create_sample_seq_for_upload(sample_id=NULL_ID, code="seq_002")
        seq3 = self._create_sample_seq_for_upload(sample_id=NULL_ID, code="seq_003")

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample_for_upload = model.SampleForUpload(
            id=sample_id,
            seqs=[seq1, seq2, seq3],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert len(sample_for_upload.seqs or []) == 3
        assert (sample_for_upload.seqs or [])[0].code == "seq_001"
        assert (sample_for_upload.seqs or [])[1].code == "seq_002"
        assert (sample_for_upload.seqs or [])[2].code == "seq_003"

        # All seqs should have NULL_ID as sample_id when sample has an id
        for seq in sample_for_upload.seqs or []:
            assert seq.sample_id == NULL_ID
            assert isinstance(seq, model.SeqForUpload)

    def test_valid_with_empty_seqs_list(self) -> None:
        """Test SampleForUpload with empty seqs list."""
        sample_id = uuid4()
        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample_for_upload = model.SampleForUpload(
            id=sample_id,
            seqs=[],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert sample_for_upload.id == sample_id
        assert len(sample_for_upload.seqs or []) == 0
        assert isinstance(sample_for_upload.seqs, list)

    def test_valid_with_seqs_and_identifiers(self) -> None:
        """Test SampleForUpload with both seqs and Identifiers."""
        sample_id = uuid4()
        identifier_for_upload = model.IdentifierForUpload(
            identifier_issuer_code="TEST_ISSUER", external_id="SAMPLE_123"
        )
        seq_upload = self._create_sample_seq_for_upload(sample_id=NULL_ID)

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample_for_upload = model.SampleForUpload(  # type: ignore[call-arg]
            id=sample_id,
            identifiers=[identifier_for_upload],
            seqs=[seq_upload],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert sample_for_upload.id == sample_id
        assert len(sample_for_upload.identifiers or []) == 1
        assert len(sample_for_upload.seqs or []) == 1
        assert (sample_for_upload.seqs or [])[0].sample_id == NULL_ID

    def test_valid_seqs_with_different_properties(self) -> None:
        """Test SampleForUpload with seqs having different properties."""
        sample_id = uuid4()
        file_id = uuid4()
        protocol_id = uuid4()

        # Create seqs with different characteristics (all with NULL_ID sample_id)
        seq_with_file = self._create_sample_seq_for_upload(
            sample_id=NULL_ID,
            code="seq_with_file",
            file_id=file_id,
            file_format=model.enum.SeqFileFormat.FASTA,
        )

        seq_with_protocol = self._create_sample_seq_for_upload(
            sample_id=NULL_ID,
            code="seq_with_protocol",
            protocol_id=protocol_id,
        )

        seq_with_quality = self._create_sample_seq_for_upload(
            sample_id=NULL_ID,
            code="seq_with_qc",
            qc_score=0.95,
            qc_result_machine=model.enum.QualityControlResult.PASS,
        )

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample = model.SampleForUpload(
            id=sample_id,
            seqs=[seq_with_file, seq_with_protocol, seq_with_quality],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert len(sample.seqs or []) == 3

        # Verify specific properties of each seq
        file_seq = next(s for s in sample.seqs or [] if s.code == "seq_with_file")
        assert file_seq.file_id == file_id
        assert file_seq.file_format == model.enum.SeqFileFormat.FASTA

        protocol_seq = next(
            s for s in sample.seqs or [] if s.code == "seq_with_protocol"
        )
        assert protocol_seq.protocol_id == protocol_id

        quality_seq = next(s for s in sample.seqs or [] if s.code == "seq_with_qc")
        assert quality_seq.qc_score == 0.95
        assert quality_seq.qc_result == model.enum.QualityControlResult.PASS

    def test_seqs_serialization_structure(self) -> None:
        """Test that seqs property maintains proper structure for serialization."""
        sample_id = uuid4()
        seq_upload = self._create_sample_seq_for_upload(sample_id=NULL_ID)

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample = model.SampleForUpload(
            id=sample_id,
            seqs=[seq_upload],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        # Test that the seqs property exists and has correct type
        assert isinstance(sample.seqs, list)
        assert len(sample.seqs or []) == 1

        # Test that each seq in the list is a SeqForUpload instance
        for seq in sample.seqs or []:
            assert isinstance(seq, model.SeqForUpload)
            assert seq.code is not None
            assert seq.contigs is not None
            assert seq.sample_id == NULL_ID

    def test_valid_seqs_with_own_sample_ids(self) -> None:
        """Test SampleForUpload without id where seqs can have their own sample_ids."""
        # When SampleForUpload has no id (NULL_ID), seqs can have their own sample_ids
        seq_sample_id1 = uuid4()
        seq_sample_id2 = uuid4()

        seq1 = self._create_sample_seq_for_upload(
            sample_id=seq_sample_id1, code="seq_001"
        )
        seq2 = self._create_sample_seq_for_upload(
            sample_id=seq_sample_id2, code="seq_002"
        )

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        sample = model.SampleForUpload(
            id=NULL_ID,  # Sample has no specific id
            seqs=[seq1, seq2],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert sample.id == None
        assert len(sample.seqs or []) == 2

        # Seqs can have their own sample_ids when sample has no id
        seq_codes_to_sample_ids = {x.code: x.sample_id for x in sample.seqs or []}
        assert seq_codes_to_sample_ids["seq_001"] == seq_sample_id1
        assert seq_codes_to_sample_ids["seq_002"] == seq_sample_id2

    def test_valid_sample_without_id_seqs_with_null_ids(self) -> None:
        """Test SampleForUpload without id where seqs also have NULL_ID sample_ids."""
        seq1 = self._create_sample_seq_for_upload(sample_id=NULL_ID, code="seq_001")
        seq2 = self._create_sample_seq_for_upload(sample_id=NULL_ID, code="seq_002")

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        # Sample without id, seqs also without specific sample_ids
        sample = model.SampleForUpload(
            id=NULL_ID,
            seqs=[seq1, seq2],
            seq_profiles=[allele_profile],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        assert sample.id == None
        assert len(sample.seqs or []) == 2

        # All seqs should have NULL_ID as sample_id
        for seq in sample.seqs or []:
            assert seq.sample_id == NULL_ID
            assert isinstance(seq, model.SeqForUpload)


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelSampleBatchForUpload:
    def setup_method(self) -> None:
        self.test_dir = Path(__file__).parent.parent.parent / "models_for_upload"

    @staticmethod
    def _create_sample_seq_for_upload(**kwargs: Any) -> model.SeqForUpload:
        """Create a sample SeqForUpload with default values and optional overrides."""
        defaults = {
            "sample_id": uuid4(),
            "code": f"seq_upload_{uuid4().hex[:8]}",
            "contigs": [model.Contig(seq="ATCGATCG")],
            "protocol_id": uuid4(),  # Required: either protocol_id or protocol_code
        }
        defaults.update(kwargs)
        return model.SeqForUpload(**defaults)  # type: ignore[arg-type]

    @staticmethod
    def _create_sample_with_seqs(
        sample_id: UUID | None = None, num_seqs: int = 1, **kwargs: Any
    ) -> model.SampleForUpload:
        """Create a SampleForUpload with specified number of SeqForUpload instances."""
        if sample_id is None:
            sample_id = uuid4()

        # Create seqs with proper sample_id based on validation rules
        seq_sample_id = NULL_ID if sample_id != NULL_ID else uuid4()
        seqs = [
            TestModelSampleBatchForUpload._create_sample_seq_for_upload(
                sample_id=seq_sample_id, code=f"seq_{i:03d}"
            )
            for i in range(num_seqs)
        ]

        allele_id = uuid4()
        allele_profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id]
        )

        defaults = {
            "id": sample_id,
            "seqs": seqs,
            "allele_profiles": [allele_profile],
            "created_in_data_collection_id": uuid4(),
        }
        defaults.update(kwargs)
        return model.SampleForUpload(**defaults)  # type: ignore[arg-type]

    def test_read_source_complete_sample_batch1_json(self) -> None:
        """Test reading sample_batch_for_upload1.json as SampleBatchForUpload model."""
        file_path = self.test_dir / "sample_batch_for_upload1.json.gz"
        with gzip.open(file_path, "rt") as f:
            data = json.load(f)
        # file_path = self.test_dir / "sample_set_for_upload1.json"
        # with open(file_path, "rt") as f:
        #     data = json.load(f)

        sample_batch = model.SampleBatchForUpload(**data)
        assert isinstance(sample_batch, model.SampleBatchForUpload)
        assert sample_batch.get_missing_allele_ids() == set()

    def test_read_source_sample_batch2_json(self) -> None:
        """Test reading sample_batch_for_upload2.json as SampleBatchForUpload model."""
        file_path = self.test_dir / "sample_batch_for_upload2.json"
        with open(file_path, "rt") as f:
            data = json.load(f)

        sample_batch = model.SampleBatchForUpload(**data)
        assert isinstance(sample_batch, model.SampleBatchForUpload)
        assert sample_batch.get_missing_allele_ids() == set()

        # Validate structure: 4 samples with different seq/contig configurations
        assert len(sample_batch.samples) == 4

        # Sample 1: 1 seq with 1 contig
        sample_for_upload1 = sample_batch.samples[0]
        assert len(sample_for_upload1.seqs or []) == 1
        assert len((sample_for_upload1.seqs or [])[0].contigs) == 1
        assert (sample_for_upload1.seqs or [])[0].code == "seq_001_single"

        # Sample 2: 1 seq with 2 contigs
        sample_for_upload2 = sample_batch.samples[1]
        assert len(sample_for_upload2.seqs or []) == 1
        assert len((sample_for_upload2.seqs or [])[0].contigs) == 2
        assert (sample_for_upload2.seqs or [])[0].code == "seq_002_double"

        # Sample 3: 2 seqs with 1 contig each
        sample_for_upload3 = sample_batch.samples[2]
        assert len(sample_for_upload3.seqs or []) == 2
        assert len((sample_for_upload3.seqs or [])[0].contigs) == 1
        assert len((sample_for_upload3.seqs or [])[1].contigs) == 1
        assert (sample_for_upload3.seqs or [])[0].code == "seq_003a_single"
        assert (sample_for_upload3.seqs or [])[1].code == "seq_003b_single"

        # Sample 4: 2 seqs with 2 contigs each
        sample_for_upload4 = sample_batch.samples[3]
        assert len(sample_for_upload4.seqs or []) == 2
        assert len((sample_for_upload4.seqs or [])[0].contigs) == 2
        assert len((sample_for_upload4.seqs or [])[1].contigs) == 2
        assert (sample_for_upload4.seqs or [])[0].code == "seq_004a_double"
        assert (sample_for_upload4.seqs or [])[1].code == "seq_004b_double"

        # Verify computed field
        assert sample_batch.has_seqs

    def test_valid_minimal(self) -> None:
        """Test valid SampleBatchForUpload with minimal data."""
        allele_id = uuid4()
        sample = model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id])
            ],
        )
        sample_set = model.SampleBatchForUpload(samples=[sample])
        assert len(sample_set.samples) == 1
        assert sample_set.alleles is None

    def test_valid_with_alleles(self) -> None:
        """Test valid SampleBatchForUpload with alleles."""
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="ATCG")
        allele_id = uuid4()
        sample = model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id])
            ],
        )
        sample_set = model.SampleBatchForUpload(samples=[sample], alleles=[allele])
        assert len(sample_set.samples or []) == 1
        assert len(sample_set.alleles or []) == 1

    def test_valid_with_multiple_samples(self) -> None:
        """Test valid SampleBatchForUpload with multiple samples including seqs."""
        # Sample with seqs
        sample_with_seqs = self._create_sample_with_seqs(num_seqs=2)

        # Sample without seqs (traditional style)
        allele_id2 = uuid4()
        sample_without_seqs = model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id2])
            ],
        )

        sample_set = model.SampleBatchForUpload(
            samples=[sample_with_seqs, sample_without_seqs]
        )
        assert len(sample_set.samples) == 2

        # Verify first sample has seqs
        assert len(sample_set.samples[0].seqs or []) == 2

        # Verify second sample has no seqs
        assert sample_set.samples[1].seqs is None

        # Test computed field
        assert sample_set.has_seqs

    def test_valid_empty_samples_list(self) -> None:
        """Test valid SampleBatchForUpload with empty samples list."""
        sample_set = model.SampleBatchForUpload(samples=[])
        assert len(sample_set.samples) == 0

    def test_valid_with_samples_containing_seqs(self) -> None:
        """Test SampleBatchForUpload where all samples contain SeqForUpload instances."""
        sample1 = self._create_sample_with_seqs(num_seqs=1)
        sample2 = self._create_sample_with_seqs(num_seqs=3)
        sample3 = self._create_sample_with_seqs(num_seqs=2)

        sample_batch = model.SampleBatchForUpload(samples=[sample1, sample2, sample3])

        assert len(sample_batch.samples) == 3
        assert len(sample_batch.samples[0].seqs or []) == 1
        assert len(sample_batch.samples[1].seqs or []) == 3
        assert len(sample_batch.samples[2].seqs or []) == 2

        # Test computed field
        assert sample_batch.has_seqs

        # Verify all seqs are SeqForUpload instances
        for sample in sample_batch.samples:
            for seq in sample.seqs or []:
                assert isinstance(seq, model.SeqForUpload)

    def test_valid_samples_with_different_seq_configurations(self) -> None:
        """Test SampleBatchForUpload with samples having different seq configurations."""
        # Sample with file-linked seqs
        file_id = uuid4()
        seq_with_file = self._create_sample_seq_for_upload(
            sample_id=NULL_ID,
            file_id=file_id,
            file_format=model.enum.SeqFileFormat.FASTA,
        )
        sample_with_file = self._create_sample_with_seqs()
        sample_with_file.seqs = [seq_with_file]

        # Sample with quality-controlled seqs
        seq_with_qc = self._create_sample_seq_for_upload(
            sample_id=NULL_ID,
            qc_score=0.95,
            qc_result_machine=model.enum.QualityControlResult.PASS,
        )
        sample_with_qc = self._create_sample_with_seqs()
        sample_with_qc.seqs = [seq_with_qc]

        # Sample with assembly protocol seqs
        protocol_id = uuid4()
        seq_with_protocol = self._create_sample_seq_for_upload(
            sample_id=NULL_ID, protocol_id=protocol_id
        )
        sample_with_protocol = self._create_sample_with_seqs()
        sample_with_protocol.seqs = [seq_with_protocol]

        sample_batch = model.SampleBatchForUpload(
            samples=[sample_with_file, sample_with_qc, sample_with_protocol]
        )

        assert len(sample_batch.samples) == 3
        assert sample_batch.has_seqs

        # Verify specific seq properties
        file_seq = (sample_batch.samples[0].seqs or [])[0]
        assert file_seq.file_id == file_id
        assert file_seq.file_format == model.enum.SeqFileFormat.FASTA

        qc_seq = (sample_batch.samples[1].seqs or [])[0]
        assert qc_seq.qc_score == 0.95
        assert qc_seq.qc_result == model.enum.QualityControlResult.PASS

        protocol_seq = (sample_batch.samples[2].seqs or [])[0]
        assert protocol_seq.protocol_id == protocol_id

    def test_valid_mixed_samples_with_and_without_seqs(self) -> None:
        """Test SampleBatchForUpload with mix of samples with and without seqs."""
        # Sample with multiple seqs
        sample_with_seqs = self._create_sample_with_seqs(num_seqs=2)

        # Sample with empty seqs list
        sample_with_empty_seqs = self._create_sample_with_seqs(num_seqs=0)

        # Sample without seqs property (None)
        allele_id = uuid4()
        sample_without_seqs = model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id])
            ],
        )

        sample_batch = model.SampleBatchForUpload(
            samples=[sample_with_seqs, sample_with_empty_seqs, sample_without_seqs]
        )

        assert len(sample_batch.samples) == 3
        assert len(sample_batch.samples[0].seqs or []) == 2  # Has seqs
        assert len(sample_batch.samples[1].seqs or []) == 0  # Empty seqs list
        assert sample_batch.samples[2].seqs is None  # No seqs property

        # Should still report has_seqs as True since at least one sample has seqs
        assert sample_batch.has_seqs

    def test_valid_sample_set_with_seqs_and_alleles(self) -> None:
        """Test SampleBatchForUpload with both sample seqs and reference alleles."""
        # Create samples with seqs
        sample1 = self._create_sample_with_seqs(num_seqs=2)
        sample2 = self._create_sample_with_seqs(num_seqs=1)

        # Create reference alleles
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="ATCGATCG")
        allele2 = model.AlleleForUpload(locus_id=uuid4(), seq="GCTAGCTA")

        sample_batch = model.SampleBatchForUpload(
            samples=[sample1, sample2], alleles=[allele1, allele2]
        )

        assert len(sample_batch.samples) == 2
        assert len(sample_batch.alleles or []) == 2
        assert sample_batch.has_seqs

        # Verify samples have seqs
        for sample in sample_batch.samples:
            assert sample.seqs is not None
            assert len(sample.seqs or []) > 0

    def test_computed_field_has_seqs_false(self) -> None:
        """Test has_seqs computed field returns False when no samples have seqs."""
        # Create samples without seqs
        allele_id1 = uuid4()
        allele_id2 = uuid4()
        samples = [
            model.SampleForUpload(
                id=uuid4(),
                sample=model.Sample(created_in_data_collection_id=uuid4()),
                seq_profiles=[
                    TestModelSeqProfileForUpload._get_allele_profile_for_ids(
                        [allele_id1]
                    )
                ],
            ),
            model.SampleForUpload(
                id=uuid4(),
                sample=model.Sample(created_in_data_collection_id=uuid4()),
                seq_profiles=[
                    TestModelSeqProfileForUpload._get_allele_profile_for_ids(
                        [allele_id2]
                    )
                ],
            ),
        ]

        sample_batch = model.SampleBatchForUpload(samples=samples)
        assert not sample_batch.has_seqs

    def test_computed_field_has_seqs_true_with_empty_seqs_list(self) -> None:
        """Test has_seqs computed field with samples having empty seqs lists."""
        # Sample with empty seqs list should not count as having seqs
        sample_with_empty_seqs = model.SampleForUpload(
            id=uuid4(),
            seqs=[],  # Empty list
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([uuid4()])
            ],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        sample_batch = model.SampleBatchForUpload(samples=[sample_with_empty_seqs])
        # Empty seqs list should result in has_seqs being False
        assert not sample_batch.has_seqs

    def test_samples_with_seqs_validation_compliance(self) -> None:
        """Test that samples with seqs follow proper validation rules."""
        # Sample with id - seqs must have NULL_ID sample_id
        sample_id = uuid4()
        seq_with_null_sample_id = self._create_sample_seq_for_upload(sample_id=NULL_ID)

        sample_with_id = model.SampleForUpload(
            id=sample_id,
            seqs=[seq_with_null_sample_id],
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([uuid4()])
            ],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        # Sample without id - seqs can have their own sample_ids
        seq_sample_id = uuid4()
        seq_with_own_sample_id = self._create_sample_seq_for_upload(
            sample_id=seq_sample_id
        )

        sample_without_id = model.SampleForUpload(
            id=NULL_ID,
            seqs=[seq_with_own_sample_id],
            seq_profiles=[
                TestModelSeqProfileForUpload._get_allele_profile_for_ids([uuid4()])
            ],
            sample=model.Sample(created_in_data_collection_id=uuid4()),
        )

        sample_batch = model.SampleBatchForUpload(
            samples=[sample_with_id, sample_without_id]
        )

        assert len(sample_batch.samples) == 2
        assert sample_batch.has_seqs

        # Verify validation compliance
        assert (sample_batch.samples[0].seqs or [])[0].sample_id == NULL_ID
        assert (sample_batch.samples[1].seqs or [])[0].sample_id == seq_sample_id


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestSampleBatchForUploadAlleleHandling:
    """Covers SampleBatchForUpload's allele-reference bookkeeping:

    get_referenced_allele_ids, get_missing_allele_ids, trim_alleles, and the
    subset/merge overrides that keep self.alleles consistent with the parent
    list.
    """

    @staticmethod
    def _make_sample(profile: model.SeqProfileForUpload) -> model.SampleForUpload:
        return model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_profiles=[profile],
        )

    @staticmethod
    def _make_allele_ids_profile(
        allele_ids: list[UUID | None],
    ) -> model.SeqProfileForUpload:
        return model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL456",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_code_map_code="MAP123",
            allele_ids=allele_ids,
            content_hash=model.SeqProfile.get_allele_profile_hash(allele_ids),
        )

    @staticmethod
    def _make_locus_allele_id_map_profile(
        locus_allele_id_map: dict[str, UUID],
    ) -> model.SeqProfileForUpload:
        return model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_code="PROTOCOL123",
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            format=model.enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_code_map_code="MAP123",
            locus_allele_id_map=locus_allele_id_map,
            content_hash=model.SeqProfile.get_allele_profile_hash(
                list(locus_allele_id_map.values())
            ),
        )

    def test_get_referenced_allele_ids_content_form(self) -> None:
        allele_id1, allele_id2 = uuid4(), uuid4()
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele_id1, allele_id2]
        )
        batch = model.SampleBatchForUpload(samples=[self._make_sample(profile)])

        assert batch.get_referenced_allele_ids() == {allele_id1, allele_id2}

    def test_get_referenced_allele_ids_allele_ids_form(self) -> None:
        allele_id1, allele_id2 = uuid4(), uuid4()
        profile = self._make_allele_ids_profile([allele_id1, None, allele_id2])
        batch = model.SampleBatchForUpload(samples=[self._make_sample(profile)])

        assert batch.get_referenced_allele_ids() == {allele_id1, allele_id2}

    def test_get_referenced_allele_ids_locus_allele_id_map_form(self) -> None:
        allele_id1, allele_id2 = uuid4(), uuid4()
        profile = self._make_locus_allele_id_map_profile(
            {"locus1": allele_id1, "locus2": allele_id2}
        )
        batch = model.SampleBatchForUpload(samples=[self._make_sample(profile)])

        assert batch.get_referenced_allele_ids() == {allele_id1, allele_id2}

    def test_get_referenced_allele_ids_across_multiple_samples_and_forms(self) -> None:
        allele_id1, allele_id2, allele_id3 = uuid4(), uuid4(), uuid4()
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id1])
        )
        sample2 = self._make_sample(self._make_allele_ids_profile([allele_id2]))
        sample3 = self._make_sample(
            self._make_locus_allele_id_map_profile({"locus1": allele_id3})
        )
        batch = model.SampleBatchForUpload(samples=[sample1, sample2, sample3])

        assert batch.get_referenced_allele_ids() == {
            allele_id1,
            allele_id2,
            allele_id3,
        }

    def test_get_missing_allele_ids_reports_uncovered_references(self) -> None:
        allele_id = uuid4()
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id])
        batch = model.SampleBatchForUpload(samples=[self._make_sample(profile)])

        assert batch.get_missing_allele_ids() == {allele_id}

    def test_get_missing_allele_ids_empty_when_covered(self) -> None:
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele.id])
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(profile)], alleles=[allele]
        )

        assert batch.get_missing_allele_ids() == set()

    def test_trim_alleles_drops_unreferenced(self) -> None:
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        allele2 = model.AlleleForUpload(locus_id=uuid4(), seq="CCCC")
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele1.id])
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(profile)], alleles=[allele1, allele2]
        )

        batch.trim_alleles()

        assert batch.alleles == [allele1]

    def test_trim_alleles_to_empty_yields_none(self) -> None:
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        batch = model.SampleBatchForUpload(samples=[], alleles=[allele])

        batch.trim_alleles()

        assert batch.alleles is None

    def test_trim_alleles_excludes_given_ids_even_if_referenced(self) -> None:
        # Simulates trimming a batch to only the alleles a remote instance
        # doesn't have yet: allele1 is referenced but already exists remotely.
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        allele2 = model.AlleleForUpload(locus_id=uuid4(), seq="CCCC")
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids(
            [allele1.id, allele2.id]
        )
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(profile)], alleles=[allele1, allele2]
        )

        assert allele1.id is not None
        batch.trim_alleles(also_exclude={allele1.id})

        assert batch.alleles == [allele2]

    def test_trim_alleles_excludes_all_yields_none(self) -> None:
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        profile = TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele.id])
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(profile)], alleles=[allele]
        )

        assert allele.id is not None
        batch.trim_alleles(also_exclude={allele.id})

        assert batch.alleles is None

    def test_subset_trims_alleles_not_referenced_by_kept_samples(self) -> None:
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        allele2 = model.AlleleForUpload(locus_id=uuid4(), seq="CCCC")
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele1.id])
        )
        sample2 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele2.id])
        )
        batch = model.SampleBatchForUpload(
            samples=[sample1, sample2], alleles=[allele1, allele2]
        )

        result = batch.subset(lambda s: s is sample1)

        assert result.samples == [sample1]
        assert result.alleles == [allele1]

    def test_merge_unions_alleles_from_both_sources_then_trims(self) -> None:
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        allele2 = model.AlleleForUpload(locus_id=uuid4(), seq="CCCC")
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele1.id])
        )
        sample2 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele2.id])
        )
        batch1 = model.SampleBatchForUpload(samples=[sample1], alleles=[allele1])
        batch2 = model.SampleBatchForUpload(samples=[sample2], alleles=[allele2])

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.samples == [sample1, sample2]
        assert {a.id for a in result.alleles or []} == {allele1.id, allele2.id}

    def test_merge_alleles_stays_none_when_all_sources_none(self) -> None:
        allele_id1, allele_id2 = uuid4(), uuid4()
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id1])
        )
        sample2 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_id2])
        )
        batch1 = model.SampleBatchForUpload(samples=[sample1], alleles=None)
        batch2 = model.SampleBatchForUpload(samples=[sample2], alleles=None)

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.alleles is None

    def test_merge_alleles_present_in_one_source_only_still_unions(self) -> None:
        # Regression guard for the "alleles=None on merge" trap: if the merge
        # just copied batches[0].alleles (None here), the second source's
        # allele1 would silently disappear even though sample2 references it.
        allele1 = model.AlleleForUpload(locus_id=uuid4(), seq="AAAA")
        other_allele_id = uuid4()
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([other_allele_id])
        )
        sample2 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele1.id])
        )
        batch1 = model.SampleBatchForUpload(samples=[sample1], alleles=None)
        batch2 = model.SampleBatchForUpload(samples=[sample2], alleles=[allele1])

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.alleles is not None
        assert {a.id for a in result.alleles} == {allele1.id}
        # sample1's reference is genuinely uncovered by either source -- the
        # merge must not paper over that by pretending nothing is missing.
        assert result.get_missing_allele_ids() == {other_allele_id}

    def test_merge_duplicate_allele_across_sources_keeps_first_occurrence(
        self,
    ) -> None:
        # Same sequence -> same hash-derived id, but different locus_id so the
        # two copies are still distinguishable objects.
        locus_id_a, locus_id_b = uuid4(), uuid4()
        allele_a = model.AlleleForUpload(locus_id=locus_id_a, seq="AAAA")
        allele_b = model.AlleleForUpload(locus_id=locus_id_b, seq="AAAA")
        assert allele_a.id == allele_b.id
        sample1 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_a.id])
        )
        sample2 = self._make_sample(
            TestModelSeqProfileForUpload._get_allele_profile_for_ids([allele_a.id])
        )
        batch1 = model.SampleBatchForUpload(samples=[sample1], alleles=[allele_a])
        batch2 = model.SampleBatchForUpload(samples=[sample2], alleles=[allele_b])

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.alleles is not None
        assert len(result.alleles) == 1
        assert result.alleles[0].locus_id == locus_id_a

    @pytest.mark.parametrize(
        ("children_field", "flag_name"),
        [
            ("read_sets", "has_read_sets"),
            ("seqs", "has_seqs"),
            ("seq_taxonomies", "has_seq_taxonomies"),
            ("seq_classifications", "has_seq_classifications"),
            ("seq_profiles", "has_seq_profiles"),
            ("pcr_measurements", "has_pcr_measurements"),
            ("ast_measurements", "has_ast_measurements"),
        ],
        ids=[
            "read-sets",
            "seqs",
            "taxonomies",
            "classifications",
            "profiles",
            "pcr",
            "ast",
        ],
    )
    @pytest.mark.parametrize(
        ("child_state", "expected"),
        [("omitted", False), ("empty", False), ("present", True)],
        ids=["none", "empty", "present"],
    )
    def test_computed_child_flags(
        self,
        children_field: str,
        flag_name: str,
        child_state: str,
        expected: bool,
    ) -> None:
        children = {"omitted": None, "empty": [], "present": [object()]}[child_state]
        sample = model.SampleForUpload.model_construct(
            _fields_set=None, **{children_field: children}
        )
        batch = model.SampleBatchForUpload.model_construct(samples=[sample])

        assert getattr(batch, flag_name) is expected

    @pytest.mark.parametrize("alleles", [None, []], ids=["none", "empty"])
    def test_trim_alleles_is_noop_when_alleles_are_absent(
        self, alleles: list[model.AlleleForUpload] | None
    ) -> None:
        batch = model.SampleBatchForUpload.model_construct(samples=[], alleles=alleles)

        batch.trim_alleles()

        assert batch.alleles is alleles

    def test_get_referenced_allele_ids_skips_non_allele_profiles(self) -> None:
        profile = model.SeqProfileForUpload.model_construct(
            seq_profile_type=model.enum.SeqProfileType.SNP
        )
        sample = model.SampleForUpload.model_construct(seq_profiles=[profile])
        batch = model.SampleBatchForUpload.model_construct(samples=[sample])

        assert batch.get_referenced_allele_ids() == set()

    def test_get_referenced_allele_ids_rejects_unknown_representation(self) -> None:
        profile = model.SeqProfileForUpload.model_construct(
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            content="",
            allele_ids=None,
            locus_allele_id_map=None,
        )
        sample = model.SampleForUpload.model_construct(seq_profiles=[profile])
        batch = model.SampleBatchForUpload.model_construct(samples=[sample])

        with pytest.raises(
            NotImplementedError, match="none of the known allele representations"
        ):
            batch.get_referenced_allele_ids()

    def test_sample_upload_result_collects_nested_errors_in_field_order(self) -> None:
        read_set_result = UploadResultWithIdentifiers()
        read_set_result.add_error("read-set-error", "Read set failed")
        seq_result = UploadResultWithIdentifiers()
        seq_result.add_error("seq-error", "Sequence failed")
        result = SampleUploadResult(read_sets=[read_set_result], seqs=[seq_result])

        assert [item.code for item in result.get_errors()] == [
            "read-set-error",
            "seq-error",
        ]

    def test_sample_upload_result_without_child_errors_is_empty(self) -> None:
        assert SampleUploadResult().get_errors() == []


@pytest.mark.parametrize("field_name", ["read_sets", "seqs", "seq_profiles"])
def test_sample_upload_result_keeps_child_identifier_results_when_serialized(
    field_name: str,
) -> None:
    """A failed child identifier survives the JSON round trip the API does."""
    identifier_result = UploadResult()
    identifier_result.add_error("0561ecd7", "Identifier refers to another object")
    child_result = UploadResultWithIdentifiers(identifiers=[identifier_result])
    sample_result = SampleUploadResult.model_validate({field_name: [child_result]})
    sample_result.propagate_child_failures()
    batch_result = SampleBatchUploadResult(samples=[sample_result])

    restored = SampleBatchUploadResult.model_validate_json(
        batch_result.model_dump_json()
    )

    restored_child = getattr(restored.samples[0], field_name)[0]
    assert restored_child.has_log_code("d8f21b6a")
    assert restored_child.identifiers is not None
    assert restored_child.identifiers[0].has_log_code("0561ecd7")


@pytest.mark.parametrize(
    ("result_class", "expected_result_id"),
    [
        (SampleUploadResult, "d8f4cd68"),
        (SampleBatchUploadResult, "0205001b"),
    ],
    ids=["sample", "sample-batch"],
)
def test_result_id_is_registered_for_polymorphic_deserialization(
    result_class: type[Result], expected_result_id: str
) -> None:
    assert result_class.RESULT_ID == expected_result_id
    assert Result._SUBCLASS_REGISTRY[expected_result_id] is result_class
    assert "RESULT_ID" not in result_class.model_fields


class TestSampleChildOrder:
    """SampleForUpload.CHILD_ORDER honours the seq foreign-key dependencies."""

    def test_seq_dependents_come_after_seq(self) -> None:
        child_order = model.SampleForUpload.get_child_order()
        assert child_order.index(model.ReadSet) < child_order.index(model.Seq)
        for dependent in (
            model.SeqProfile,
            model.SeqClassification,
            model.SeqTaxonomy,
        ):
            assert child_order.index(model.Seq) < child_order.index(dependent), (
                f"{dependent.__name__} must be uploaded after Seq"
            )


_GIT_COMMIT_HASH = "818520be" + "0" * 32
_GIT_REPOSITORY_URI = "https://github.com/example/juno-assembly"


def _protocol_for_upload_data(**overrides: Any) -> dict[str, Any]:
    """Return valid ProtocolForUpload field values, applying any overrides."""
    git_commit_hash = overrides.get("git_commit_hash", _GIT_COMMIT_HASH)
    protocol_type = overrides.get("protocol_type", model.enum.ProtocolType.ASSEMBLY)
    set_code = next(
        (
            overrides.get(field_name)
            for field_name in (
                "locus_set_code",
                "seq_category_set_code",
                "ref_seq_code",
            )
            if overrides.get(field_name) is not None
        ),
        "no-set",
    )
    data: dict[str, Any] = {
        "code": overrides.get(
            "code",
            f"caller-defined-{protocol_type.name}-{set_code}-{git_commit_hash}",
        ),
        "name": f"Protocol {git_commit_hash}",
        "protocol_type": protocol_type,
        "git_repository_uri": _GIT_REPOSITORY_URI,
        "git_commit_hash": git_commit_hash,
    }
    data.update(overrides)
    return data


def _make_protocol_for_upload(**overrides: Any) -> model.ProtocolForUpload:
    """Create a valid ProtocolForUpload, applying any field overrides."""
    return model.ProtocolForUpload(**_protocol_for_upload_data(**overrides))


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestModelProtocolForUpload:
    """Covers ProtocolForUpload's own validation: caller code and derived id, commit, type and
    set rules."""

    def test_caller_code_is_retained(self) -> None:
        protocol = _make_protocol_for_upload()

        assert protocol.code == (f"caller-defined-ASSEMBLY-no-set-{_GIT_COMMIT_HASH}")

    def test_missing_code_is_rejected(self) -> None:
        data = _protocol_for_upload_data()
        del data["code"]

        with pytest.raises(ValidationError, match="Field required"):
            model.ProtocolForUpload(**data)

    def test_empty_code_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="at least 1 character"):
            _make_protocol_for_upload(code="")

    def test_id_derived_when_omitted(self) -> None:
        protocol = _make_protocol_for_upload()

        assert protocol.id == protocol.get_derived_id()

    def test_null_id_replaced_by_derived_id(self) -> None:
        protocol = _make_protocol_for_upload(id=NULL_ID)

        assert protocol.id == protocol.get_derived_id()

    def test_id_derivation_is_deferred_until_set_code_is_resolved(self) -> None:
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code="SALM.CGMLST",
        )

        assert protocol.locus_set_id == NULL_ID
        assert protocol.id == NULL_ID

        protocol.locus_set_id = uuid4()
        assert protocol.get_derived_id() == model.Protocol.derive_id(
            _GIT_COMMIT_HASH,
            protocol.protocol_type,
            locus_set_id=protocol.locus_set_id,
            seq_profile_type=protocol.seq_profile_type,
        )

    def test_derived_id_accepted(self) -> None:
        derived_id = _make_protocol_for_upload().id
        protocol = _make_protocol_for_upload(id=derived_id)

        assert protocol.id == derived_id

    def test_wrong_id_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must equal"):
            _make_protocol_for_upload(id=uuid4())

    def test_is_not_persistable_protocol(self) -> None:
        protocol = _make_protocol_for_upload()

        assert isinstance(protocol, model.Protocol)
        assert not model.ProtocolForUpload.model_entity().persistable

    @pytest.mark.parametrize("field_name", ["git_commit_hash", "git_repository_uri"])
    def test_missing_git_field_rejected(self, field_name: str) -> None:
        data = _protocol_for_upload_data()
        data[field_name] = None

        with pytest.raises(ValidationError, match="must be filled"):
            model.ProtocolForUpload(**data)

    @pytest.mark.parametrize("protocol_type", list(model.enum.ProtocolType))
    def test_all_protocol_types_are_accepted(
        self, protocol_type: model.enum.ProtocolType
    ) -> None:
        overrides: dict[str, Any] = {"protocol_type": protocol_type}
        if protocol_type == model.enum.ProtocolType.SEQ_CLASSIFICATION:
            overrides["seq_category_set_code"] = "SALM.SEROTYPE"
        if protocol_type == model.enum.ProtocolType.SEQ_PROFILE:
            overrides["locus_set_code"] = "SALM.CGMLST"
            overrides["seq_profile_type"] = model.enum.SeqProfileType.ALLELE
        if protocol_type == model.enum.ProtocolType.SEQ_DISTANCE:
            overrides.update(
                seq_distance_type=model.enum.SeqDistanceType.ALLELE_HAMMING,
                is_integer_distance=True,
                max_stored_distance=100.0,
                locus_set_code="SALM.CGMLST",
            )

        protocol = _make_protocol_for_upload(**overrides)

        assert protocol.protocol_type == protocol_type

    @pytest.mark.parametrize(
        "field_name, value",
        [
            ("seq_distance_type", model.enum.SeqDistanceType.ALLELE_HAMMING),
            ("is_integer_distance", True),
            ("max_stored_distance", 100.0),
        ],
    )
    def test_distance_fields_rejected(self, field_name: str, value: Any) -> None:
        with pytest.raises(ValidationError, match="must be empty"):
            _make_protocol_for_upload(**{field_name: value})

    @pytest.mark.parametrize(
        "code",
        [
            "JUNO_ASSEMBLY",
            "arbitrary/caller code",
            f"JUNO_ASSEMBLY.ASSEMBLY.{'1' * 40}",
        ],
    )
    def test_arbitrary_code_is_accepted(self, code: str) -> None:
        protocol = _make_protocol_for_upload(code=code)

        assert protocol.code == code

    def test_caller_code_is_independent_of_set_code(self) -> None:
        protocol = _make_protocol_for_upload(
            code="caller-managed-profile",
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code="SALM.CGMLST",
        )

        assert protocol.code == "caller-managed-profile"
        assert protocol.locus_set_id == NULL_ID

    def test_optional_set_reference_is_accepted_for_any_protocol_type(self) -> None:
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_DISTANCE,
            seq_distance_type=model.enum.SeqDistanceType.ALLELE_HAMMING,
            is_integer_distance=True,
            max_stored_distance=100.0,
            locus_set_code="SALM.CGMLST",
        )

        assert protocol.locus_set_id == NULL_ID

    def test_same_commit_other_set_is_other_protocol(self) -> None:
        overrides: dict[str, Any] = {
            "protocol_type": model.enum.ProtocolType.SEQ_PROFILE,
            "seq_profile_type": model.enum.SeqProfileType.ALLELE,
        }
        cgmlst = _make_protocol_for_upload(
            code="caller-profile-cgmlst",
            locus_set_code="MRSA.CGMLST",
            locus_set_id=uuid4(),
            **overrides,
        )
        wgmlst = _make_protocol_for_upload(
            code="caller-profile-wgmlst",
            locus_set_code="MRSA.WGMLST",
            locus_set_id=uuid4(),
            **overrides,
        )

        assert cgmlst.code != wgmlst.code
        assert cgmlst.id != wgmlst.id

    def test_repository_uri_not_in_identity(self) -> None:
        protocol = _make_protocol_for_upload()
        renamed = _make_protocol_for_upload(
            git_repository_uri="https://github.com/example/renamed-assembly"
        )

        assert (renamed.code, renamed.id) == (protocol.code, protocol.id)

    @pytest.mark.parametrize(
        "protocol_type, seq_profile_type, overrides",
        [
            (model.enum.ProtocolType.SEQ_CLASSIFICATION, None, {}),
            (
                model.enum.ProtocolType.SEQ_CLASSIFICATION,
                None,
                {"seq_category_set_id": uuid4()},
            ),
            (model.enum.ProtocolType.SEQ_PROFILE, model.enum.SeqProfileType.ALLELE, {}),
            (
                model.enum.ProtocolType.SEQ_PROFILE,
                model.enum.SeqProfileType.SNP,
                {"ref_seq_id": uuid4()},
            ),
        ],
    )
    def test_set_code_required(
        self,
        protocol_type: model.enum.ProtocolType,
        seq_profile_type: model.enum.SeqProfileType | None,
        overrides: dict[str, Any],
    ) -> None:
        with pytest.raises(ValidationError, match="must be filled"):
            _make_protocol_for_upload(
                protocol_type=protocol_type,
                seq_profile_type=seq_profile_type,
                **overrides,
            )

    @pytest.mark.parametrize(
        "overrides",
        [
            {"locus_set_code": "SALM.CGMLST"},
            {"seq_category_set_code": "SALM.SEROTYPE"},
            {
                "protocol_type": model.enum.ProtocolType.SEQ_PROFILE,
                "seq_profile_type": model.enum.SeqProfileType.ALLELE,
                "locus_set_code": "SALM.CGMLST",
                "seq_category_set_code": "SALM.SEROTYPE",
            },
        ],
    )
    def test_other_set_rejected(self, overrides: dict[str, Any]) -> None:
        with pytest.raises(ValidationError, match="must be empty"):
            _make_protocol_for_upload(**overrides)

    def test_set_id_given_with_code_kept(self) -> None:
        locus_set_id = uuid4()
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code="SALM.CGMLST",
            locus_set_id=locus_set_id,
        )

        assert protocol.locus_set_id == locus_set_id

    def test_to_protocol_drops_upload_fields(self) -> None:
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code="SALM.CGMLST",
            locus_set_id=uuid4(),
        )

        stored = protocol.to_protocol()

        assert type(stored) is model.Protocol
        assert stored.model_dump() == protocol.model_dump(
            include=set(model.Protocol.model_fields)
        )

    def test_to_protocol_rejects_unresolved_set_ids(self) -> None:
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code="SALM.CGMLST",
        )

        with pytest.raises(ValueError, match="Set ids must be resolved"):
            protocol.to_protocol()

    def test_json_round_trip_keeps_everything(self) -> None:
        protocol = _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            locus_set_code="SALM.CGMLST",
            locus_set_id=uuid4(),
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            git_commit_tag="v1.2.3",
            description="A commit of the pipeline",
            props={"key": "value"},
        )

        result = model.ProtocolForUpload.model_validate(
            protocol.model_dump(mode="json")
        )

        assert result == protocol
        assert result.id == protocol.get_derived_id()


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestSampleBatchForUploadProtocolHandling:
    """Covers SampleBatchForUpload.protocols: unique codes, the referenced-protocol
    helpers, trim_protocols, and the subset/merge overrides that keep self.protocols
    consistent with the parent list.
    """

    @staticmethod
    def _make_sample(
        protocol_id: UUID = NULL_ID, protocol_code: str | None = None
    ) -> model.SampleForUpload:
        seq = model.SeqForUpload(  # type: ignore[call-arg]
            code=f"seq_{uuid4().hex[:8]}",
            contigs=[model.Contig(seq="ATCGATCG")],
            protocol_id=protocol_id,
            protocol_code=protocol_code,
        )
        return model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seqs=[seq],
        )

    @staticmethod
    def _make_unresolved_profile(locus_set_code: str) -> model.ProtocolForUpload:
        return _make_protocol_for_upload(
            protocol_type=model.enum.ProtocolType.SEQ_PROFILE,
            seq_profile_type=model.enum.SeqProfileType.ALLELE,
            locus_set_code=locus_set_code,
        )

    def test_duplicate_code_rejected(self) -> None:
        protocol = _make_protocol_for_upload()

        with pytest.raises(ValidationError, match="unique codes"):
            model.SampleBatchForUpload(samples=[], protocols=[protocol, protocol])

    def test_protocols_default_to_none(self) -> None:
        batch = model.SampleBatchForUpload(samples=[])

        assert batch.protocols is None

    def test_get_referenced_protocol_ids_over_child_types(self) -> None:
        seq_protocol_id, read_set_protocol_id = uuid4(), uuid4()
        sample = self._make_sample(protocol_id=seq_protocol_id)
        sample.read_sets = [
            model.ReadSetForUpload(protocol_id=read_set_protocol_id),
            model.ReadSetForUpload(protocol_code="SEQUENCING.ILLUMINA"),
        ]
        batch = model.SampleBatchForUpload(
            samples=[sample, self._make_sample(protocol_code="X")]
        )

        assert batch.get_referenced_protocol_ids() == {
            seq_protocol_id,
            read_set_protocol_id,
        }
        assert batch.get_referenced_protocol_codes() == {"SEQUENCING.ILLUMINA", "X"}

    def test_get_unreferenced_protocols_by_id_and_code(self) -> None:
        by_id = _make_protocol_for_upload(git_commit_hash="1" * 40)
        by_code = _make_protocol_for_upload(git_commit_hash="2" * 40)
        unreferenced = _make_protocol_for_upload(git_commit_hash="3" * 40)
        batch = model.SampleBatchForUpload(
            samples=[
                self._make_sample(protocol_id=by_id.id),
                self._make_sample(protocol_code=by_code.code),
            ],
            protocols=[by_id, by_code, unreferenced],
        )

        assert batch.get_unreferenced_protocols() == [unreferenced]

    def test_trim_protocols_drops_unreferenced(self) -> None:
        referenced = _make_protocol_for_upload(git_commit_hash="1" * 40)
        unreferenced = _make_protocol_for_upload(git_commit_hash="2" * 40)
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_id=referenced.id)],
            protocols=[referenced, unreferenced],
        )

        batch.trim_protocols()

        assert batch.protocols == [referenced]

    def test_trim_protocols_to_empty_yields_none(self) -> None:
        batch = model.SampleBatchForUpload(
            samples=[], protocols=[_make_protocol_for_upload()]
        )

        batch.trim_protocols()

        assert batch.protocols is None

    def test_trim_protocols_keeps_code_referenced_protocol_without_resolved_id(
        self,
    ) -> None:
        referenced = self._make_unresolved_profile("SALM.CGMLST")
        unreferenced = self._make_unresolved_profile("SALM.WGMLST")
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_code=referenced.code)],
            protocols=[referenced, unreferenced],
        )

        batch.trim_protocols()

        assert batch.protocols == [referenced]

    def test_subset_trims_protocols_not_referenced_by_kept_samples(self) -> None:
        protocol1 = _make_protocol_for_upload(git_commit_hash="1" * 40)
        protocol2 = _make_protocol_for_upload(git_commit_hash="2" * 40)
        sample1 = self._make_sample(protocol_id=protocol1.id)
        sample2 = self._make_sample(protocol_id=protocol2.id)
        batch = model.SampleBatchForUpload(
            samples=[sample1, sample2], protocols=[protocol1, protocol2]
        )

        result = batch.subset(lambda x: x is sample1)

        assert result.protocols == [protocol1]

    def test_merge_unions_protocols_first_occurrence_wins(self) -> None:
        protocol1 = _make_protocol_for_upload(git_commit_hash="1" * 40)
        protocol2 = _make_protocol_for_upload(git_commit_hash="2" * 40)
        protocol1_copy = protocol1.model_copy(update={"description": "copy"})
        batch1 = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_id=protocol1.id)],
            protocols=[protocol1],
        )
        batch2 = model.SampleBatchForUpload(
            samples=[
                self._make_sample(protocol_id=protocol1.id),
                self._make_sample(protocol_id=protocol2.id),
            ],
            protocols=[protocol1_copy, protocol2],
        )

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.protocols == [protocol1, protocol2]
        assert result.protocols[0].description is None

    def test_merge_keeps_protocols_with_unresolved_ids_by_code(self) -> None:
        protocol1 = self._make_unresolved_profile("SALM.CGMLST")
        protocol2 = self._make_unresolved_profile("SALM.WGMLST")
        batch1 = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_code=protocol1.code)],
            protocols=[protocol1],
        )
        batch2 = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_code=protocol2.code)],
            protocols=[protocol2],
        )

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.protocols == [protocol1, protocol2]

    def test_merge_protocols_stay_none_when_all_sources_none(self) -> None:
        batch1 = model.SampleBatchForUpload(samples=[self._make_sample(uuid4())])
        batch2 = model.SampleBatchForUpload(samples=[self._make_sample(uuid4())])

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.protocols is None

    def test_json_round_trip_keeps_protocols(self) -> None:
        protocol = _make_protocol_for_upload()
        batch = model.SampleBatchForUpload(
            samples=[self._make_sample(protocol_id=protocol.id)],
            protocols=[protocol],
        )

        result = model.SampleBatchForUpload.model_validate(
            batch.model_dump(mode="json")
        )

        assert result.protocols == [protocol]


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestSeqCategoryForUpload:
    """Covers SeqCategory.derive_id and SeqCategoryForUpload: the set reference and the
    derived id.
    """

    def test_derive_id_is_reproducible_and_depends_on_set_code_and_code(self) -> None:
        assert model.SeqCategory.derive_id("SET", "X") == model.SeqCategory.derive_id(
            "SET", "X"
        )
        assert model.SeqCategory.derive_id("SET", "X") != model.SeqCategory.derive_id(
            "SET", "Y"
        )
        assert model.SeqCategory.derive_id("SET", "X") != model.SeqCategory.derive_id(
            "OTHER", "X"
        )

    def test_derive_id_keeps_the_case_of_the_code(self) -> None:
        assert model.SeqCategory.derive_id(
            "SET", "Enteritidis"
        ) != model.SeqCategory.derive_id("SET", "ENTERITIDIS")

    def test_derive_id_is_pinned(self) -> None:
        # Reference data and stored categories depend on these ids: they must not change.
        assert model.SeqCategory.derive_id("SALM.SEROTYPE", "Enteritidis") == UUID(
            "d30b4c8f-ac47-5951-b1b4-a42c9df5dd88"
        )

    def test_id_is_derived_from_set_code(self) -> None:
        category = model.SeqCategoryForUpload(
            code="X", name="x", seq_category_set_code="SET"
        )

        assert category.id == model.SeqCategory.derive_id("SET", "X")

    def test_id_waits_for_set_id_resolution(self) -> None:
        category = model.SeqCategoryForUpload(
            code="X", name="x", seq_category_set_id=uuid4()
        )

        assert category.id == NULL_ID
        with pytest.raises(ValueError, match="must be resolved"):
            category.to_seq_category()

    def test_set_reference_is_required(self) -> None:
        with pytest.raises(ValidationError, match="seq_category_set_code"):
            model.SeqCategoryForUpload(code="X", name="x")

    def test_given_id_must_be_the_derived_one(self) -> None:
        with pytest.raises(ValidationError, match="must equal"):
            model.SeqCategoryForUpload(
                id=uuid4(), code="X", name="x", seq_category_set_code="SET"
            )

    def test_to_seq_category_drops_the_set_code(self) -> None:
        set_id = uuid4()
        category = model.SeqCategoryForUpload(
            code="X", name="x", seq_category_set_id=set_id, seq_category_set_code="SET"
        )

        result = category.to_seq_category()

        assert type(result) is model.SeqCategory
        assert result.id == model.SeqCategory.derive_id("SET", "X")
        assert (result.code, result.name, result.seq_category_set_id) == (
            "X",
            "x",
            set_id,
        )


@pytest.mark.scenario_ids("TC-SEC-31-01")
class TestSampleBatchForUploadSeqCategoryHandling:
    """Covers SampleBatchForUpload.seq_categories: unique codes, trimming and merging."""

    @staticmethod
    def _make_category(code: str) -> model.SeqCategoryForUpload:
        return model.SeqCategoryForUpload(
            code=code, name=code.lower(), seq_category_set_code="SET"
        )

    @staticmethod
    def _make_sample(
        category_code: str | None = None, category_id: UUID = NULL_ID
    ) -> model.SampleForUpload:
        classification = model.SeqClassificationForUpload(  # type: ignore[call-arg]
            protocol_code="CLASSIFIER",
            primary_category_id=category_id,
            primary_category_code=category_code,
            format=model.enum.SeqClassificationFormat.PRIMARY_CATEGORY_ONLY,
            content_hash=NULL_ID,
            content="",
        )
        return model.SampleForUpload(
            id=uuid4(),
            sample=model.Sample(created_in_data_collection_id=uuid4()),
            seq_classifications=[classification],
        )

    def test_duplicate_code_rejected(self) -> None:
        category = self._make_category("X")

        with pytest.raises(ValidationError, match="unique codes"):
            model.SampleBatchForUpload(samples=[], seq_categories=[category, category])

    def test_trim_keeps_categories_referenced_by_code_or_id(self) -> None:
        by_code = self._make_category("A")
        by_id = self._make_category("B")
        unreferenced = self._make_category("C")
        batch = model.SampleBatchForUpload(
            samples=[
                self._make_sample(category_code="A"),
                self._make_sample(category_id=by_id.id),
            ],
            seq_categories=[by_code, by_id, unreferenced],
        )

        assert batch.get_unreferenced_seq_categories() == [unreferenced]
        batch.trim_seq_categories()

        assert batch.seq_categories == [by_code, by_id]

    def test_trim_to_empty_yields_none(self) -> None:
        batch = model.SampleBatchForUpload(
            samples=[], seq_categories=[self._make_category("A")]
        )

        batch.trim_seq_categories()

        assert batch.seq_categories is None

    def test_subset_trims_categories_of_dropped_samples(self) -> None:
        sample_a = self._make_sample(category_code="A")
        sample_b = self._make_sample(category_code="B")
        category_a, category_b = self._make_category("A"), self._make_category("B")
        batch = model.SampleBatchForUpload(
            samples=[sample_a, sample_b], seq_categories=[category_a, category_b]
        )

        result = batch.subset(lambda x: x is sample_a)

        assert result.seq_categories == [category_a]

    def test_merge_unions_categories_by_code_first_occurrence_wins(self) -> None:
        category_a = self._make_category("A")
        category_a_other_name = category_a.model_copy(update={"name": "other"})
        category_b = self._make_category("B")
        batch1 = model.SampleBatchForUpload(
            samples=[self._make_sample(category_code="A")],
            seq_categories=[category_a],
        )
        batch2 = model.SampleBatchForUpload(
            samples=[
                self._make_sample(category_code="A"),
                self._make_sample(category_code="B"),
            ],
            seq_categories=[category_a_other_name, category_b],
        )

        result = model.SampleBatchForUpload.merge([batch1, batch2])

        assert result.seq_categories == [category_a, category_b]
