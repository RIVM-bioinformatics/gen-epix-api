"""Define seqdb domain models for domain.model.seq.upload."""

import datetime
import json
from collections.abc import Iterable, Sequence
from typing import Any, ClassVar, Self, cast
from uuid import UUID

from pydantic import Field, computed_field, model_validator

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.base import validate_int_enum_value
from gen_epix.commondb.domain.model.upload import (
    BaseBatchForUpload,
    BaseBatchUploadResult,
    DataIssue,
    IdentifiersMixin,
    ParentForUpload,
    ParentUploadResult,
    UploadResult,
    UploadResultWithIdentifiers,
)
from gen_epix.etl.model import LogItem
from gen_epix.seqdb.domain import enum
from gen_epix.seqdb.domain.model.seq.category import SeqCategory
from gen_epix.seqdb.domain.model.seq.classification import (
    SeqClassification,
    SeqTaxonomy,
)
from gen_epix.seqdb.domain.model.seq.distance import (
    CalculateSeqDistancesEtlResult,
)
from gen_epix.seqdb.domain.model.seq.locus import Allele
from gen_epix.seqdb.domain.model.seq.pheno import AstMeasurement, PcrMeasurement
from gen_epix.seqdb.domain.model.seq.profile import SeqProfile, SeqProfileIdentifier
from gen_epix.seqdb.domain.model.seq.protocol import Protocol
from gen_epix.seqdb.domain.model.seq.reads import ReadSet, ReadSetIdentifier
from gen_epix.seqdb.domain.model.seq.sample import Sample, SampleIdentifier
from gen_epix.seqdb.domain.model.seq.seq import (
    Seq,
    SeqIdentifier,
)
from gen_epix.util import copy_model_field

_PROTOCOL_ID_DESCRIPTION = (
    "The UUID of the protocol, if available. If not available, the null ID is put. "
    "Must be present if protocol_code is not present. The use of protocol_id is "
    "preferred over protocol_code since the latter may change."
)
_PROTOCOL_CODE_DESCRIPTION = (
    "The code of the protocol. Must be present if protocol_id is not present. "
    "The use of protocol_code is meant for situations where the protocol_id is "
    "not known, but the code is and/or improves human interpretation."
)


class ValidateRefDataIdCodeMixin:
    """Encapsulates the requirement to identify upload reference data by an ID or a code.

    Model validation: Each configured ID-and-code field pair must contain a
    non-null ID or a code so reference data can be resolved during upload.
    """

    REFDATA_FIELD_ID_CODE_PAIRS: ClassVar[list[tuple[str, str]]] = []

    @model_validator(mode="after")
    def _validate_refdata(self) -> Self:
        """Require a code or non-null ID for every configured reference-data pair."""
        for refdata_id_field, refdata_code_field in self.REFDATA_FIELD_ID_CODE_PAIRS:
            refdata_code = getattr(self, refdata_code_field)
            refdata_id = getattr(self, refdata_id_field)
            if not refdata_code and refdata_id == NULL_ID:
                raise ValueError(
                    f"Either {refdata_code_field} or {refdata_id_field} must be provided."
                )
        return self


class ReadSetForUpload(ReadSet, IdentifiersMixin, ValidateRefDataIdCodeMixin):
    """Represents a read set intended for upload."""

    ENTITY: ClassVar = ReadSet.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "ReadSetForUpload"

    IDENTIFIER_CLASS: ClassVar = ReadSetIdentifier
    REFDATA_FIELD_ID_CODE_PAIRS: ClassVar = [
        ("protocol_id", "protocol_code"),
    ]

    sample_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the sample that the read set is associated with. If not available, the null ID is put.",
    )
    protocol_id: UUID = Field(
        default=NULL_ID,
        description=_PROTOCOL_ID_DESCRIPTION,
    )
    protocol_code: str | None = Field(
        default=None,
        description=_PROTOCOL_CODE_DESCRIPTION,
        max_length=255,
    )


class SeqForUpload(Seq, IdentifiersMixin, ValidateRefDataIdCodeMixin):
    """Represents a sequence intended for upload."""

    ENTITY: ClassVar = Seq.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "SeqForUpload"
    IDENTIFIER_CLASS: ClassVar = SeqIdentifier
    REFDATA_FIELD_ID_CODE_PAIRS: ClassVar = [
        ("protocol_id", "protocol_code"),
    ]

    sample_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the sample that the sequence is associated with. If not available, the null ID is put.",
    )
    protocol_id: UUID = Field(
        default=NULL_ID,
        description=_PROTOCOL_ID_DESCRIPTION,
    )
    protocol_code: str | None = Field(
        default=None,
        description=_PROTOCOL_CODE_DESCRIPTION,
        max_length=255,
    )


class SeqProfileForUpload(SeqProfile, IdentifiersMixin, ValidateRefDataIdCodeMixin):
    # Upload representations defer validation until normalization; inherited
    # unsupported format handlers are intentional.
    # pylint: disable=abstract-method
    """Represents a sequence profile record intended for upload.

    It extends SeqProfile with identifier and reference-data code fields.

    Model validation: Exactly one representation is accepted for allele, MLVA,
    and k-mer profiles. Ordered representations derive content and its hash;
    code-map representations require a locus code map.
    """

    ENTITY: ClassVar = SeqProfile.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "SeqProfileForUpload"

    IDENTIFIER_CLASS: ClassVar = SeqProfileIdentifier
    REFDATA_FIELD_ID_CODE_PAIRS: ClassVar = [
        ("protocol_id", "protocol_code"),
    ]

    sample_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the sample that the sequence profile is associated with. If not available, the null ID is put.",
    )
    seq_id: UUID | None = Field(
        default=None,
        description="The UUID of the sequence that the sequence profile was derived from, if available.",
    )
    protocol_id: UUID = Field(
        default=NULL_ID,
        description=_PROTOCOL_ID_DESCRIPTION,
    )
    protocol_code: str | None = Field(
        default=None,
        description=_PROTOCOL_CODE_DESCRIPTION,
        max_length=255,
    )
    content: str = Field(
        default="",
        description="String representation of the sequence profile, with the format depending on the sequence profile format. Must be present if another for-upload representation is not provided.",
    )
    aligned_nucleotide_seq: str | None = Field(
        default=None,
        description="The full nucleotide sequence aligned to the reference sequence as a for-upload representation for SNP sequence profiles. Must be present if content is not provided.",
    )
    locus_code_map_id: UUID | None = Field(
        default=None,
        description="The id of the locus code map that has to be used to map locus codes to locus IDs, if available. Must be provided if locus_code_map_code is not provided and the profile is given as locus_allele_id_map or locus_repeat_number_map, which are keyed by locus code. Only the loci of the protocol's locus set are read from those maps; other locus codes are left out with a warning. The use of locus_code_map_id is preferred over locus_code_map_code since the latter may change.",
    )
    locus_code_map_code: str | None = Field(
        default=None,
        description="The code of the locus code map that has to be used to map locus codes to locus IDs, if available. Must be provided if locus_code_map_id is not provided and the profile is given as locus_allele_id_map or locus_repeat_number_map. The use of locus_code_map_code is meant for situations where the locus_code_map_id is not known, but the code is and/or improves human interpretation.",
        max_length=255,
    )
    allele_ids: list[UUID | None] | None = Field(
        default=None,
        description="List of all allele IDs detected for this sample and for the loci within the locus set, in the order of the locus set. Loci that are not present must have None as allele ID. Must be present if allele_profile and locus_allele_id_map are not provided: these 3 properties are different representations of the same data that can be chosen between.",
    )
    locus_allele_id_map: dict[str, UUID] | None = Field(
        default=None,
        description="A mapping from locus codes to allele ids, which are the hashes of the allele sequence, for all detected loci, in any order and if available. Must be present if allele_profile and alleles are not provided: these 3 properties are different representations of the same data that can be chosen between.",
    )
    repeat_numbers: list[int | None] | None = Field(
        default=None,
        description="List of all repeat numbers detected for this sample and for the loci within the locus set, in the order of the locus set. Loci that are not present must have None as repeat number. Must be present if mlva_profile and locus_repeat_number_map are not provided: these 3 properties are different representations of the same data that can be chosen between.",
    )
    locus_repeat_number_map: dict[str, int | None] | None = Field(
        default=None,
        description="A mapping from locus codes to repeat numbers for all detected loci, in any order and if available. Undetected loci must have None as repeat number or may be omitted. Must be present if mlva_profile and repeat_numbers are not provided: these 3 properties are different representations of the same data that can be chosen between.",
    )
    kmer_frequency_map: dict[str, float] | None = Field(
        default=None,
        description="A mapping from locus codes to repeat numbers for all detected loci, in any order and if available. Undetected loci must have None as repeat number or may be omitted. Must be present if kmer_profile is not provided: these 2 properties are different representations of the same data that can be chosen between.",
    )

    @model_validator(mode="before")
    @classmethod
    def _validate_json_profile_has_representation(cls, value: Any) -> Any:
        """Reject empty MLVA and k-mer uploads before inherited JSON parsing."""
        if not isinstance(value, dict):
            return value
        profile_type_value = value.get("seq_profile_type")
        if profile_type_value is None:
            return value
        try:
            profile_type = enum.SeqProfileType(
                validate_int_enum_value(enum.SeqProfileType, profile_type_value)
            )
        except (KeyError, ValueError):
            return value

        representation_fields = {
            enum.SeqProfileType.MLVA: (
                "content",
                "repeat_numbers",
                "locus_repeat_number_map",
            ),
            enum.SeqProfileType.SNP: ("content", "aligned_nucleotide_seq"),
            enum.SeqProfileType.KMER: ("content", "kmer_frequency_map"),
        }.get(profile_type)
        if representation_fields is None:
            return value

        for field_name in representation_fields:
            if (
                value.get(field_name, "") != ""
                if field_name == "content"
                else value.get(field_name) is not None
            ):
                return value
        raise ValueError(
            "Exactly one of "
            f"{cls._get_representation_list(representation_fields)} must be provided."
        )

    @staticmethod
    def _get_representation_list(field_names: tuple[str, ...]) -> str:
        """Format representation names for a validation error message."""
        if len(field_names) == 1:
            return field_names[0]
        if len(field_names) == 2:
            return f"{field_names[0]} or {field_names[1]}"
        return f"{', '.join(field_names[:-1])}, or {field_names[-1]}"

    def _validate_exactly_one_representation(
        self,
        representations: tuple[tuple[str, bool], ...],
    ) -> None:
        """Require exactly one named profile representation.

        Args:
            representations: Representation names paired with their presence flags.

        Raises:
            ValueError: If none or more than one representation is provided.
        """
        if sum(is_provided for _, is_provided in representations) != 1:
            raise ValueError(
                "Exactly one of "
                f"{self._get_representation_list(tuple(name for name, _ in representations))} "
                "must be provided."
            )

    def _require_locus_code_map(self, representation_name: str) -> None:
        """Require a locus code map for a map-based profile representation.

        Args:
            representation_name: The representation that requires the code map.

        Raises:
            ValueError: If neither a locus code-map ID nor code is provided.
        """
        if (
            self.locus_code_map_id is None or self.locus_code_map_id == NULL_ID
        ) and self.locus_code_map_code is None:
            raise ValueError(
                "locus_code_map_id or locus_code_map_code must be provided when "
                f"{representation_name} is used."
            )

    def _validate_locus_profile_upload(self) -> Self:
        """Require non-empty content for a locus profile upload.

        Returns:
            The validated upload model.

        Raises:
            ValueError: If profile content is empty.
        """
        if self.content == "":
            raise ValueError("content must be provided.")
        return self

    def _validate_snp_profile_upload(self) -> Self:
        """Require content or an aligned sequence for an SNP profile upload.

        Returns:
            The validated upload model.

        Raises:
            ValueError: If neither SNP representation is provided.
        """
        if self.content == "" and self.aligned_nucleotide_seq is None:
            raise ValueError(
                "content or aligned_nucleotide_seq must be provided for SNP profiles."
            )
        # TODO: When content is provided, the parent SeqProfile._validate_content validator
        # has already parsed the JSON, validated required NextClade fields, and
        # computed/verified the hash. Nothing more to do here.
        # When aligned_nucleotide_seq is provided (content == ""), the parent skips
        # validation and the conversion to content + hash computation will be
        # implemented here.

        return self

    def _validate_allele_profile_upload(self) -> Self:
        """Validate and normalize an allele-profile upload representation.

        Returns:
            The validated upload model.

        Raises:
            ValueError: If representations conflict, map data lacks a code map, or a
                supplied hash differs from the derived allele-profile hash.
        """
        # Preserve idempotent validation while rejecting contradictory representations.
        if (
            self.content != ""
            and self.allele_ids is not None
            and self.locus_allele_id_map is None
        ):
            expected_content = SeqProfile.get_ordered_allele_ids_representation(
                self.allele_ids
            )
            if self.content != expected_content:
                raise ValueError("Provided content does not match allele_ids")
            return self
        self._validate_exactly_one_representation(
            (
                ("content", self.content != ""),
                ("allele_ids", self.allele_ids is not None),
                ("locus_allele_id_map", self.locus_allele_id_map is not None),
            )
        )

        if self.allele_ids is not None:
            self.content = SeqProfile.get_ordered_allele_ids_representation(
                self.allele_ids
            )
            computed_profile_hash = SeqProfile.get_allele_profile_hash(self.allele_ids)
            if self.content_hash == NULL_ID:
                self.content_hash = computed_profile_hash
            elif self.content_hash != computed_profile_hash:
                raise ValueError(
                    "Provided allele profile hash does not match computed hash"
                )
        elif self.locus_allele_id_map is not None:
            self._require_locus_code_map("locus_allele_id_map")
        return self

    def _validate_mlva_profile_upload(self) -> Self:
        """Validate and normalize an MLVA-profile upload representation.

        Returns:
            The validated upload model.

        Raises:
            ValueError: If representations conflict, map data lacks a code map, or a
                supplied hash differs from the derived MLVA-profile hash.
        """
        # Preserve idempotent validation while rejecting contradictory representations.
        if (
            self.content != ""
            and self.repeat_numbers is not None
            and self.locus_repeat_number_map is None
        ):
            expected_repeat_numbers = json.loads(
                SeqProfile.get_ordered_repeat_numbers_representation(
                    self.repeat_numbers
                )
            )
            if json.loads(self.content) != expected_repeat_numbers:
                raise ValueError("Provided content does not match repeat_numbers")
            return self
        self._validate_exactly_one_representation(
            (
                ("content", self.content != ""),
                ("repeat_numbers", self.repeat_numbers is not None),
                (
                    "locus_repeat_number_map",
                    self.locus_repeat_number_map is not None,
                ),
            )
        )

        if self.repeat_numbers is not None:
            self.content = SeqProfile.get_ordered_repeat_numbers_representation(
                self.repeat_numbers
            )
            computed_profile_hash = SeqProfile.get_mlva_profile_hash(
                self.repeat_numbers
            )
            if self.content_hash == NULL_ID:
                self.content_hash = computed_profile_hash
            elif self.content_hash != computed_profile_hash:
                raise ValueError(
                    "Provided MLVA profile hash does not match computed hash"
                )
        elif self.locus_repeat_number_map is not None:
            self._require_locus_code_map("locus_repeat_number_map")
        return self

    def _validate_kmer_profile_upload(self) -> Self:
        """Validate and normalize a k-mer-profile upload representation.

        Returns:
            The validated upload model.

        Raises:
            ValueError: If representations conflict or a supplied hash differs from
                the derived k-mer-profile hash.
        """
        # Preserve idempotent validation while rejecting contradictory representations.
        if self.content != "" and self.kmer_frequency_map is not None:
            if json.loads(self.content) != self.kmer_frequency_map:
                raise ValueError("Provided content does not match kmer_frequency_map")
            return self
        self._validate_exactly_one_representation(
            (
                ("content", self.content != ""),
                ("kmer_frequency_map", self.kmer_frequency_map is not None),
            )
        )

        if self.kmer_frequency_map is not None:
            self.content = json.dumps(self.kmer_frequency_map)
            computed_profile_hash = SeqProfile.get_kmer_profile_hash(
                self.kmer_frequency_map
            )
            if self.content_hash == NULL_ID:
                self.content_hash = computed_profile_hash
            elif self.content_hash != computed_profile_hash:
                raise ValueError(
                    "Provided k-mer profile hash does not match computed hash"
                )
        return self

    # Validate upload representations per profile type and normalize the ordered ones.
    @model_validator(mode="after")
    def _validate_model(self) -> Self:
        """Apply validation for the selected sequence-profile type."""
        validators = {
            enum.SeqProfileType.LOCUS: self._validate_locus_profile_upload,
            enum.SeqProfileType.ALLELE: self._validate_allele_profile_upload,
            enum.SeqProfileType.SNP: self._validate_snp_profile_upload,
            enum.SeqProfileType.MLVA: self._validate_mlva_profile_upload,
            enum.SeqProfileType.KMER: self._validate_kmer_profile_upload,
        }
        return validators[self.seq_profile_type]()


class AlleleForUpload(Allele):
    """Represents an allele intended for upload."""

    ENTITY: ClassVar = Allele.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "AlleleForUpload"

    locus_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the locus, if available. If not available, the null ID is put.",
    )


class ProtocolForUpload(Protocol):
    """Represents a protocol carried by a sample upload.

    A sample upload registers it in the same unit of work as its samples. The code is
    supplied by the caller and is not interpreted or derived by this model.

    Its id follows from the protocol type, commit hash and resolved set ids. When a set
    id is not supplied, the upload resolves the set code and derives the id before
    storing the protocol.

    Model validation: git_repository_uri and git_commit_hash are required. Any protocol
    type is allowed, subject to the inherited type-dependent field validation. The set
    code of a required set field is required; optional set references are also accepted.
    The id is derived once set ids are known; a given id must equal the derived one.
    """

    ENTITY: ClassVar = Protocol.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "ProtocolForUpload"
    # The set code field of each set id field
    SET_CODE_FIELDS: ClassVar[dict[str, str]] = {
        "locus_set_id": "locus_set_code",
        "seq_category_set_id": "seq_category_set_code",
        "ref_seq_id": "ref_seq_code",
    }

    id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the protocol. Must equal Protocol.derive_id of its "
        "identity fields. If the null ID is put, it is derived once set ids are known.",
    )
    code: str = Field(
        min_length=1,
        description="The caller-supplied code of the protocol.",
        max_length=255,
    )
    locus_set_code: str | None = Field(
        default=None,
        min_length=1,
        description="The code of the locus set, when required or optionally referenced. "
        "The upload resolves it to locus_set_id.",
        max_length=255,
    )
    seq_category_set_code: str | None = Field(
        default=None,
        min_length=1,
        description="The code of the seq category set, for a SEQ_CLASSIFICATION "
        "protocol or an optional category-set reference. The upload resolves it to "
        "seq_category_set_id.",
        max_length=255,
    )
    ref_seq_code: str | None = Field(
        default=None,
        min_length=1,
        description="The code of the reference sequence, for a reference-based "
        "SEQ_PROFILE protocol or an optional reference-sequence reference. The upload "
        "resolves it to ref_seq_id.",
        max_length=255,
    )

    @model_validator(mode="before")
    @classmethod
    def _fill_set_id_placeholder(cls, data: Any) -> Any:
        """Put the null id in a set id field whose set is given by code.

        Protocol requires the set id of some protocol types; the upload fills it in from
        the code.
        """
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for set_id_field, set_code_field in cls.SET_CODE_FIELDS.items():
            if data.get(set_code_field) and data.get(set_id_field) is None:
                data[set_id_field] = NULL_ID
        return data

    def get_derived_id(self) -> UUID:
        """Return the id derived from this protocol's identity fields."""
        return self.derive_id(
            cast(str, self.git_commit_hash),
            self.protocol_type,
            ref_seq_id=self.ref_seq_id,
            seq_category_set_id=self.seq_category_set_id,
            locus_set_id=self.locus_set_id,
            seq_profile_type=self.seq_profile_type,
            seq_distance_type=self.seq_distance_type,
        )

    @model_validator(mode="after")
    def _validate_upload_protocol(self) -> Self:
        """Require Git metadata and derive the protocol id."""
        if self.git_repository_uri is None or self.git_commit_hash is None:
            raise ValueError(
                "git_repository_uri and git_commit_hash must be filled for a protocol "
                "for upload."
            )
        set_field = self.get_set_field(self.protocol_type, self.seq_profile_type)
        for set_id_field, set_code_field in self.SET_CODE_FIELDS.items():
            _, optional_protocol_types = Protocol.PROTOCOL_TYPE_FIELD_DEPENDENCIES[
                set_id_field
            ]
            has_set_reference = (
                getattr(self, set_code_field) is not None
                or getattr(self, set_id_field) is not None
            )
            if set_id_field == set_field:
                if not getattr(self, set_code_field):
                    raise ValueError(
                        f"{set_code_field} must be filled for a protocol for upload of "
                        f"type {self.protocol_type.name}."
                    )
            elif self.protocol_type in optional_protocol_types:
                continue
            elif has_set_reference:
                raise ValueError(
                    f"{set_code_field} and {set_id_field} must be empty for a protocol "
                    f"for upload of type {self.protocol_type.name}: its set is "
                    f"{set_field or 'none'}."
                )
        unresolved_set_id = any(
            getattr(self, set_id_field) == NULL_ID
            and getattr(self, set_code_field) is not None
            for set_id_field, set_code_field in self.SET_CODE_FIELDS.items()
        )
        if not unresolved_set_id:
            derived_id = self.get_derived_id()
            if self.id == NULL_ID:
                self.id = derived_id
            elif self.id != derived_id:
                raise ValueError(
                    f"Protocol id {self.id} must equal {derived_id}, derived from its "
                    "identity fields."
                )
        return self

    def to_protocol(self) -> Protocol:
        """Return the protocol to store after verifying its derived identity.

        Returns:
            The protocol without the upload-only fields and with its derived id.

        Raises:
            ValueError: If a set id is unresolved or the supplied id differs from the
                derived id.
        """
        unresolved_set_id = any(
            getattr(self, set_id_field) == NULL_ID
            and getattr(self, set_code_field) is not None
            for set_id_field, set_code_field in self.SET_CODE_FIELDS.items()
        )
        if unresolved_set_id:
            raise ValueError(
                "Set ids must be resolved before converting a protocol for upload."
            )
        derived_id = self.get_derived_id()
        if self.id not in (NULL_ID, derived_id):
            raise ValueError(
                f"Protocol id {self.id} must equal {derived_id}, derived from its "
                "identity fields."
            )
        protocol_data = self.model_dump(include=set(Protocol.model_fields))
        protocol_data["id"] = derived_id
        return Protocol.model_validate(protocol_data)


class SeqCategoryForUpload(SeqCategory):
    """Represents a sequence category carried by a sample upload.

    A sample upload creates it in the same unit of work as its samples, unless a
    category with its code is already stored. The stored category then wins, also when
    its name differs. Codes and names are supplied by the caller and are not
    interpreted by this model.

    Its id is SeqCategory.derive_id of its set code and code. The upload resolves the
    set code to the set id, or the set id to the set code when only the id is given,
    and derives the id.

    Model validation: the set must be given by id or by code. When the set code is
    known, the id is derived; a given id must equal the derived one.
    """

    ENTITY: ClassVar = SeqCategory.model_entity().clone(update={"persistable": False})
    NAME: ClassVar = "SeqCategoryForUpload"

    id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the category. Must equal SeqCategory.derive_id of its "
        "set code and code. If the null ID is put, it is derived once the set code is "
        "known.",
    )
    code: str = Field(
        min_length=1, description="The code of the category", max_length=255
    )
    name: str = Field(
        min_length=1, description="The name of the category", max_length=255
    )
    seq_category_set_id: UUID = Field(
        default=NULL_ID,
        description="The ID of the sequence category set. If not available, the null "
        "ID is put and seq_category_set_code must be given.",
    )
    seq_category_set_code: str | None = Field(
        default=None,
        min_length=1,
        description="The code of the sequence category set. Must be present if "
        "seq_category_set_id is not present. The upload resolves it to "
        "seq_category_set_id, or fills it in from seq_category_set_id.",
        max_length=255,
    )

    @model_validator(mode="after")
    def _validate_upload_category(self) -> Self:
        """Require a set reference and derive the id when the set code is known."""
        if not self.seq_category_set_code:
            if self.seq_category_set_id == NULL_ID:
                raise ValueError(
                    "seq_category_set_id or seq_category_set_code must be filled for "
                    "a category for upload."
                )
            return self
        derived_id = self.derive_id(self.seq_category_set_code, self.code)
        if self.id == NULL_ID:
            self.id = derived_id
        elif self.id != derived_id:
            raise ValueError(
                f"Category id {self.id} must equal {derived_id}, derived from its set "
                "code and code."
            )
        return self

    def to_seq_category(self) -> SeqCategory:
        """Return the category to store, without the upload-only fields.

        Raises:
            ValueError: If the set id or the set code is unresolved, or the id differs
                from the derived id.
        """
        if self.seq_category_set_id == NULL_ID or not self.seq_category_set_code:
            raise ValueError(
                "The set id and code must be resolved before converting a category "
                "for upload."
            )
        derived_id = self.derive_id(self.seq_category_set_code, self.code)
        if self.id not in (NULL_ID, derived_id):
            raise ValueError(
                f"Category id {self.id} must equal {derived_id}, derived from its set "
                "code and code."
            )
        category_data = self.model_dump(include=set(SeqCategory.model_fields))
        category_data["id"] = derived_id
        category_data["seq_category_set"] = None
        return SeqCategory.model_validate(category_data)


class SeqClassificationForUpload(SeqClassification, ValidateRefDataIdCodeMixin):
    """Represents a sequence classification intended for upload.

    It extends SeqClassification with reference-data code fields.

    Model validation: Content validation is not implemented yet, so classification
    content is accepted unchanged after inherited validation.
    """

    ENTITY: ClassVar = SeqClassification.model_entity().clone(
        update={"persistable": False}
    )
    NAME: ClassVar = "SeqClassificationForUpload"
    REFDATA_FIELD_ID_CODE_PAIRS: ClassVar = [
        ("protocol_id", "protocol_code"),
        ("primary_category_id", "primary_category_code"),
    ]

    sample_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the sample that the sequence classification is associated with. If not available, the null ID is put.",
    )
    seq_id: UUID | None = Field(
        default=None,
        description="The UUID of the sequence that the sequence classification was derived from, if available.",
    )
    protocol_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the protocol, if available. If not available, the null ID is put. Must be present if protocol_code is not present. The use of protocol_id is preferred over protocol_code since the latter may change.",
    )
    protocol_code: str | None = Field(
        default=None,
        description="The code of the protocol. Must be present if protocol_id is not present. The use of protocol_code is meant for situations where the protocol_id is not known, but the code is and/or improves human interpretation.",
        max_length=255,
    )
    primary_category_id: UUID = Field(
        default=NULL_ID,
        description="The UUID of the primary category, if available. If not available, the null ID is put. Must be present if primary_category_code is not present. The use of primary_category_id is preferred over primary_category_code since the latter may change.",
    )
    primary_category_code: str | None = Field(
        default=None,
        description="The code of the primary category. Must be present if primary_category_id is not present. The use of primary_category_code is meant for situations where the primary_category_id is not known, but the code is and/or improves human interpretation.",
        max_length=255,
    )

    @model_validator(mode="after")
    def _validate_content(self) -> Self:
        """Reserve post-validation for future classification-content verification."""
        # TODO: add validation
        return self


# TODO: add PcrMeasurementForUpload and update SampleForUpload accordingly
# TODO: add AstMeasurementForUpload and update SampleForUpload accordingly
# TODO: add SeqTaxonomyForUpload and update SampleForUpload accordingly
# TODO: add SeqClassificationForUpload and update SampleForUpload accordingly


class SampleForUpload(ParentForUpload):
    """Represents a sample intended for upload, together with any relevant associated data."""

    ENTITY: ClassVar = ParentForUpload.model_entity().clone()
    NAME = "SampleForUpload"

    IDENTIFIER_CLASS: ClassVar = SampleIdentifier
    PARENT_CLASS: ClassVar = Sample
    PARENT_FIELD_NAME: ClassVar = "sample"
    CHILD_FOR_UPLOAD_CLASS_MAP: ClassVar = {
        ReadSet: ReadSetForUpload,
        Seq: SeqForUpload,
        SeqTaxonomy: SeqTaxonomy,
        SeqClassification: SeqClassificationForUpload,
        SeqProfile: SeqProfileForUpload,
        PcrMeasurement: PcrMeasurement,
        AstMeasurement: AstMeasurement,
    }
    CHILDREN_FIELD_NAME_MAP: ClassVar = {
        ReadSet: "read_sets",
        Seq: "seqs",
        SeqTaxonomy: "seq_taxonomies",
        SeqClassification: "seq_classifications",
        SeqProfile: "seq_profiles",
        PcrMeasurement: "pcr_measurements",
        AstMeasurement: "ast_measurements",
    }
    CHILD_PARENT_ID_FIELD_NAME_MAP: ClassVar = {
        x: "sample_id" for x in CHILD_FOR_UPLOAD_CLASS_MAP.keys()
    }
    CHILD_INTRA_PARENT_LINKS_MAP: ClassVar = {
        Seq: [("read_set_id", ReadSet), ("read_set2_id", ReadSet)],
        SeqClassification: [("seq_id", Seq)],
        SeqProfile: [("seq_id", Seq)],
        SeqTaxonomy: [("seq_id", Seq)],
    }

    # Parent
    sample: Sample | None = Field(
        default=None,
        description="The sample model itself, if to be created or updated as a whole.",
    )

    # Children
    read_sets: list[ReadSetForUpload] | None = Field(
        default=None,
        description="The read sets associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    seqs: list[SeqForUpload] | None = Field(
        default=None,
        description="The sequences associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    seq_taxonomies: list[SeqTaxonomy] | None = Field(
        default=None,
        description="The taxonomies associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    seq_classifications: list[SeqClassificationForUpload] | None = Field(
        default=None,
        description="The classifications associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    seq_profiles: list[SeqProfileForUpload] | None = Field(
        default=None,
        description="The sequence profiles associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    pcr_measurements: list[PcrMeasurement] | None = Field(
        default=None,
        description="The PCR measurements associated with the sample. If None, this element is not taken into consideration during the upload.",
    )
    ast_measurements: list[AstMeasurement] | None = Field(
        default=None,
        description="The AST measurements associated with the sample. If None, this element is not taken into consideration during the upload.",
    )


class SampleDataIssue(DataIssue):
    """Represents an issue found while uploading a sample or its associated data."""


class SampleUploadResult(ParentUploadResult):
    """Represents the outcome of uploading one sample and its associated data.

    Result field names match ``SampleForUpload`` fields to support caller processing.
    """

    RESULT_ID: ClassVar[str] = "d8f4cd68"
    ENTITY: ClassVar = ParentUploadResult.model_entity().clone()
    NAME: ClassVar = "SampleUploadResult"

    PARENT_FOR_UPLOAD_CLASS: ClassVar = SampleForUpload  # type: ignore[assignment]

    data_issues: list[SampleDataIssue] = copy_model_field(
        ParentUploadResult, "data_issues"
    )

    read_sets: list[UploadResultWithIdentifiers] | None = Field(
        default=None,
        description="The results of uploading the read sets associated with the sample, if any were provided, in the same order as provided.",
    )
    seqs: list[UploadResultWithIdentifiers] | None = Field(
        default=None,
        description="The results of uploading the sequences associated with the sample, if any were provided, in the same order as provided.",
    )
    seq_taxonomies: list[UploadResult] | None = Field(
        default=None,
        description="The results of uploading the seq taxonomies associated with the sample, if any were provided, in the same order as provided.",
    )
    seq_classifications: list[UploadResult] | None = Field(
        default=None,
        description="The results of uploading the seq classifications associated with the sample, if any were provided, in the same order as provided.",
    )
    seq_profiles: list[UploadResultWithIdentifiers] | None = Field(
        default=None,
        description="The results of uploading the sequence profiles associated with the sample, if any were provided, in the same order as provided.",
    )
    pcr_measurements: list[UploadResult] | None = Field(
        default=None,
        description="The results of uploading the PCR measurements associated with the sample, if any were provided, in the same order as provided.",
    )
    ast_measurements: list[UploadResult] | None = Field(
        default=None,
        description="The results of uploading the AST measurements associated with the sample, if any were provided, in the same order as provided.",
    )

    def get_errors(self) -> list[LogItem]:
        """Get all data issues that are errors."""
        log_items = super().get_errors()
        result_groups = (
            self.identifiers,
            self.read_sets,
            self.seqs,
            self.seq_taxonomies,
            self.seq_classifications,
            self.seq_profiles,
            self.pcr_measurements,
            self.ast_measurements,
        )
        for results in result_groups:
            _extend_upload_result_errors(log_items, results)
        return log_items


def _extend_upload_result_errors(
    log_items: list[LogItem], results: Iterable[UploadResult] | None
) -> None:
    """Append errors from a child-result group in its existing order."""
    if results:
        for result in results:
            log_items.extend(result.get_errors())


class SampleBatchForUpload(BaseBatchForUpload):
    """Represents a batch of samples intended for upload.

    The batch can include new reference data required to store its samples: alleles,
    commit-derived protocols and sequence categories.

    Model validation: Batch protocol codes and batch category codes must be unique.
    """

    ENTITY: ClassVar = SampleForUpload.model_entity().clone()
    NAME: ClassVar = "SampleBatchForUpload"

    PARENT_FOR_UPLOAD_CLASS: ClassVar = SampleForUpload
    PARENTS_FOR_UPLOAD_FIELD_NAME: ClassVar = "samples"

    samples: list[SampleForUpload] = Field(
        description="The samples to be uploaded.",
    )

    # New reference data required to enable storage of the sample data
    alleles: list[AlleleForUpload] | None = Field(
        default=None,
        description="All unique allele_ids present in any of the sample allele profiles and that are not yet stored. Their locus_id must be set either to the correct locus ID or to the NULL_ID. In the latter case the locus_id will be derived from the allele profiles, where this information is implicitly or explicitly stored. Providing the new alleles separately allows to provide them only once instead of repeatedly for each allele profile that contains them. In addition, it avoids having to have two separate calls, first to store the new alleles and then the new profiles. Any additional alleles that were already stored, or are not known to be stored, may be included as well.",
    )

    protocols: list[ProtocolForUpload] | None = Field(
        default=None,
        description="Protocols that children in this batch reference and that may not "
        "be stored yet. Their codes are supplied by the caller. They are created in the "
        "same unit of work as the samples. A protocol that is already stored identically "
        "is skipped; see UploadSamplesCommand for the rules a new one must meet. Codes "
        "must be unique within the batch.",
    )

    seq_categories: list[SeqCategoryForUpload] | None = Field(
        default=None,
        description="Sequence categories that classifications in this batch reference "
        "by code and that may not be stored yet. A category whose code is already "
        "stored is skipped and the stored one is used, also when its name differs. A "
        "new one is created in the same unit of work as the samples, with a warning. "
        "Codes must be unique within the batch.",
    )

    @model_validator(mode="after")
    def _validate_unique_seq_category_codes(self) -> Self:
        """Require each batch category code to occur only once."""
        codes = [x.code for x in self.seq_categories or []]
        duplicates = sorted({x for x in codes if codes.count(x) > 1})
        if duplicates:
            raise ValueError(
                f"Batch seq categories must have unique codes, duplicated: {duplicates}."
            )
        return self

    @model_validator(mode="after")
    def _validate_unique_protocol_codes(self) -> Self:
        """Require each batch protocol code to occur only once."""
        codes = [x.code for x in self.protocols or []]
        duplicates = sorted({x for x in codes if codes.count(x) > 1})
        if duplicates:
            raise ValueError(
                f"Batch protocols must have unique codes, duplicated: {duplicates}."
            )
        return self

    # Computed fields
    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_read_sets(self) -> bool:
        """Indicates whether there are any read sets in the sample set."""
        return any(len(x.read_sets or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_seqs(self) -> bool:
        """Indicates whether there are any sequences in the sample set."""
        return any(len(x.seqs or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_seq_taxonomies(self) -> bool:
        """Indicates whether there are any seq taxonomies in the sample set."""
        return any(len(x.seq_taxonomies or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_seq_classifications(self) -> bool:
        """Indicates whether there are any seq classifications in the sample set."""
        return any(len(x.seq_classifications or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_seq_profiles(self) -> bool:
        """Indicates whether there are any sequence profiles in the sample set."""
        return any(len(x.seq_profiles or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_pcr_measurements(self) -> bool:
        """Indicates whether there are any PCR measurements in the sample set."""
        return any(len(x.pcr_measurements or []) > 0 for x in self.samples)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def has_ast_measurements(self) -> bool:
        """Indicates whether there are any AST measurements in the sample set."""
        return any(len(x.ast_measurements or []) > 0 for x in self.samples)

    def get_referenced_allele_ids(self) -> set[UUID]:
        """Return every allele id referenced by any sample's allele profiles.

        Handles all three SeqProfileForUpload allele representations
        (locus_allele_id_map, allele_ids, content) rather than trusting a
        single one, since a profile can be normalized to carry more than one
        of them at once (e.g. allele_ids input also derives content).

        Raises:
            NotImplementedError: If an allele profile has no supported
                representation from which to determine allele IDs.
        """
        referenced: set[UUID] = set()
        for sample in self.samples:
            for profile in sample.seq_profiles or []:
                if profile.seq_profile_type != enum.SeqProfileType.ALLELE:
                    continue
                if profile.locus_allele_id_map is not None:
                    referenced.update(
                        x for x in profile.locus_allele_id_map.values() if x != NULL_ID
                    )
                elif profile.allele_ids is not None:
                    referenced.update(
                        x for x in profile.allele_ids if x is not None and x != NULL_ID
                    )
                elif profile.content != "":
                    referenced.update(
                        x for x in profile.get_allele_ids() if x is not None
                    )
                else:
                    raise NotImplementedError(
                        "Unable to determine referenced allele ids: profile "
                        "carries none of the known allele representations."
                    )
        return referenced

    def get_missing_allele_ids(self) -> set[UUID]:
        """Return referenced allele ids that are absent from self.alleles."""
        present = {x.id for x in (self.alleles or [])}
        return self.get_referenced_allele_ids() - present

    def trim_alleles(self, *, also_exclude: Iterable[UUID] | None = None) -> None:
        """Drop alleles from self.alleles that no profile references, in place.

        also_exclude additionally drops alleles already known to exist
        elsewhere (e.g. already stored on a remote seqdb instance) even
        though they are referenced: the server only needs to be sent alleles
        it doesn't have yet. This is the one place allele trimming happens,
        so a caller preparing a batch for upload to a remote instance can
        pass its already-stored allele ids here rather than filtering
        separately.
        """
        if not self.alleles:
            return
        referenced = self.get_referenced_allele_ids()
        exclude = set(also_exclude) if also_exclude is not None else None
        trimmed = [
            x
            for x in self.alleles
            if x.id in referenced and (not exclude or x.id not in exclude)
        ]
        self.alleles = trimmed or None

    def _get_children_with_protocol(self) -> list[Any]:
        """Return every child of every sample, all of which reference a protocol."""
        return [
            child
            for sample in self.samples
            for field_name in SampleForUpload.CHILDREN_FIELD_NAME_MAP.values()
            for child in getattr(sample, field_name) or []
        ]

    def get_referenced_protocol_ids(self) -> set[UUID]:
        """Return every protocol id referenced by any child of any sample.

        Children that reference their protocol by code only (protocol_id is the null
        ID) are not included; see get_referenced_protocol_codes.
        """
        return {
            x.protocol_id
            for x in self._get_children_with_protocol()
            if x.protocol_id != NULL_ID
        }

    def get_referenced_protocol_codes(self) -> set[str]:
        """Return every protocol code referenced by any child of any sample."""
        return {
            x.protocol_code
            for x in self._get_children_with_protocol()
            if getattr(x, "protocol_code", None)
        }

    def get_unreferenced_protocols(self) -> list[ProtocolForUpload]:
        """Return the batch protocols that no child references, by id or by code."""
        referenced_ids = self.get_referenced_protocol_ids()
        referenced_codes = self.get_referenced_protocol_codes()
        return [
            x
            for x in self.protocols or []
            if x.id not in referenced_ids and x.code not in referenced_codes
        ]

    def trim_protocols(self) -> None:
        """Drop protocols from self.protocols that no child references, in place."""
        if not self.protocols:
            return
        unreferenced_protocols = self.get_unreferenced_protocols()
        unreferenced_ids = {x.id for x in unreferenced_protocols if x.id != NULL_ID}
        unreferenced_codes = {x.code for x in unreferenced_protocols}
        self.protocols = [
            x
            for x in self.protocols
            if x.id not in unreferenced_ids and x.code not in unreferenced_codes
        ] or None

    def get_referenced_seq_category_keys(self) -> tuple[set[UUID], set[str]]:
        """Return the category ids and codes that any classification references."""
        classifications = [
            x for sample in self.samples for x in sample.seq_classifications or []
        ]
        ids = {
            x.primary_category_id
            for x in classifications
            if x.primary_category_id != NULL_ID
        }
        codes = {x.primary_category_code for x in classifications}
        return ids, {x for x in codes if x}

    def get_unreferenced_seq_categories(self) -> list[SeqCategoryForUpload]:
        """Return the batch categories that no classification references."""
        referenced_ids, referenced_codes = self.get_referenced_seq_category_keys()
        return [
            x
            for x in self.seq_categories or []
            if x.code not in referenced_codes
            and (x.id == NULL_ID or x.id not in referenced_ids)
        ]

    def trim_seq_categories(self) -> None:
        """Drop categories from self.seq_categories that nothing references, in place."""
        if not self.seq_categories:
            return
        unreferenced_codes = {x.code for x in self.get_unreferenced_seq_categories()}
        self.seq_categories = [
            x for x in self.seq_categories if x.code not in unreferenced_codes
        ] or None

    def _rebuild_with_parents(
        self,
        parents: list[ParentForUpload],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Rebuild with a new parent list, then re-trim the batch reference data to match it."""
        result = super()._rebuild_with_parents(parents, id=id, created_at=created_at)
        result.trim_alleles()
        result.trim_protocols()
        result.trim_seq_categories()
        return result

    @classmethod
    def merge(
        cls,
        batches: Sequence[Self],
        *,
        id: UUID | None = None,
        created_at: datetime.datetime | None = None,
    ) -> Self:
        """Merge batches, unioning alleles, protocols and categories before pruning.

        Union rather than the base class's plain "copy batches[0]" behavior:
        result.alleles must cover every source's alleles or the merged batch
        can reference alleles present in neither source (a hard error
        server-side). Stays None only when every source's alleles is None -
        a non-None result here can manufacture a spurious "missing allele"
        requirement out of nothing. Protocols are unioned the same way, since a child may
        reference a protocol that only another source carries. A protocol whose id awaits
        set-code resolution is deduplicated by code instead. Categories are unioned by
        code.
        """
        cls._check_mergeable(batches)
        allele_map: dict[UUID, AlleleForUpload] = {}
        any_alleles_present = False
        for batch in batches:
            if batch.alleles is not None:
                any_alleles_present = True
                for allele in batch.alleles:
                    assert allele.id is not None
                    allele_map.setdefault(allele.id, allele)
        merged_alleles = list(allele_map.values()) if any_alleles_present else None
        protocol_map: dict[UUID | str, ProtocolForUpload] = {}
        for batch in batches:
            for protocol in batch.protocols or []:
                protocol_key = protocol.id if protocol.id != NULL_ID else protocol.code
                protocol_map.setdefault(protocol_key, protocol)
        seq_category_map: dict[str, SeqCategoryForUpload] = {}
        for batch in batches:
            for seq_category in batch.seq_categories or []:
                seq_category_map.setdefault(seq_category.code, seq_category)
        seed = batches[0].model_copy(
            update={
                "alleles": merged_alleles,
                "protocols": list(protocol_map.values()) or None,
                "seq_categories": list(seq_category_map.values()) or None,
            }
        )
        parents = [
            parent for batch in batches for parent in batch.get_parents_for_upload()
        ]
        return seed._rebuild_with_parents(parents, id=id, created_at=created_at)


class SampleBatchUploadResult(BaseBatchUploadResult):
    """Represents the result of uploading a batch of samples."""

    RESULT_ID: ClassVar[str] = "0205001b"
    ENTITY: ClassVar = SampleBatchForUpload.model_entity().clone()
    NAME: ClassVar = "SampleBatchUploadResult"

    BATCH_FOR_UPLOAD_CLASS: ClassVar = SampleBatchForUpload  # type: ignore[assignment]
    PARENT_RESULT_CLASS: ClassVar = SampleUploadResult  # type: ignore[assignment]

    samples: list[SampleUploadResult] = Field(
        description="The results of uploading the individual samples, in the same order as provided."
    )
    seq_distances: list[CalculateSeqDistancesEtlResult] | None = Field(
        default=None,
        description="The results of calculating distances between sequences, if this was performed as part of the upload.",
    )
