"""Define seqdb domain models for domain.model.seq.base."""

import base64
import binascii
import hashlib
import json
import typing
from enum import IntEnum
from typing import Annotated, Any, ClassVar, Self
from uuid import UUID

from pydantic import (
    Field,
    JsonValue,
    computed_field,
    field_serializer,
    field_validator,
    model_validator,
)

from gen_epix.biocodec import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    DnaCompactSeqCodec,
    GzipSeqCodec,
    JdnaSeqCodec,
    SeqCodec,
    SeqInfo,
)
from gen_epix.commondb.domain.model import Model, validate_int_enum_value
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.seqdb.domain import enum
from gen_epix.seqdb.domain.literal import NEXTCLADE_REQUIRED_SEQ_KEYS


class ContentMixin[FormatType: IntEnum]:
    """Encapsulates formatted content and a content hash for a model.

    Model validation: Subclasses must validate the relationship between their
    content, format, and content hash.
    """

    _FORMAT_TYPE_CLASS: ClassVar[type[FormatType]] = None  # type: ignore[assignment]

    # Annotation-only: an assigned Field lingers as class attr -> pydantic shadow warning
    format: Annotated[
        FormatType,
        Field(
            description="The representation format of the content.",
        ),
    ]
    content_hash: Annotated[
        UUID,
        Field(
            description="A 128-bit hash code of the content represented as UUID.",
        ),
    ]
    content: Annotated[
        str,
        Field(
            description="The content in a specified format. Depending on the format, the content2 field may be used as well e.g. to optimize performance."
        ),
    ]
    content2: Annotated[
        str | None,
        Field(
            default=None,
            description="The second part of the content, if applicabe, depending on the specified format.",
        ),
    ]

    @field_validator("format", mode="before")
    @classmethod
    def _validate_format(cls, value: str | float | FormatType) -> FormatType:
        """Convert the supplied value to the content format enum used by the subclass."""
        if cls._FORMAT_TYPE_CLASS is None:
            for base in getattr(cls, "__orig_bases__", []):  # type: ignore[unreachable]
                if typing.get_origin(base) is not ContentMixin:
                    continue
                cls._FORMAT_TYPE_CLASS = format_class = typing.get_args(base)[0]  # type: ignore[assigment]
        return validate_int_enum_value(cls._FORMAT_TYPE_CLASS, value)  # type: ignore[return-value]

    # TODO: discuss and implement content hash validation per format
    @model_validator(mode="after")
    def _validate_content(self) -> Self:
        """Validate that the content hash matches the content."""
        raise NotImplementedError(
            "Content validation must be implemented in the model using the mixin, as it depends on the format and content fields."
        )

    @field_serializer("format")
    def _serialize_format(self, value: FormatType) -> int:
        """Serialize the format enum to its integer value."""
        return value.value


class QualityMixin:
    """Encapsulates qualitative and numeric quality-control data for a model.

    Quality can be assessed by an automated process, a manual (human) process, or
    both. The manual assessment, when provided (i.e. not PENDING), supersedes the
    automated one. The effective assessment is exposed through the `qc_result`
    computed property.
    """

    qc_result_machine: Annotated[
        enum.QualityControlResult,
        Field(
            default=enum.QualityControlResult.PENDING,
            description="The quality of the result as determined by an automated process. Superseded by qc_result_human when the latter is not PENDING.",
        ),
    ]
    qc_result_human: Annotated[
        enum.QualityControlResult,
        Field(
            default=enum.QualityControlResult.PENDING,
            description="The quality of the result as determined by a manual assessment. When not PENDING, this value supersedes qc_result_machine.",
        ),
    ]
    qc_score: Annotated[
        float | None,
        Field(
            default=None,
            description="The quality of the result, as a numerical value. A higher score indicates better quality. The range and interpretation of this value is not in scope of the application and must be defined by the user.",
        ),
    ]
    qc_report: Annotated[
        JsonValue | None,
        Field(
            default=None,
            description="A detailed report of the quality control results, which can include any relevant information such as metrics, logs, or other data that provides insights into the quality of the result. The structure and content of this report is not defined by the application and must be determined by the user. The only condition is that the data are JSON serializable.",
        ),
    ]

    @field_validator("qc_result_machine", "qc_result_human", mode="before")
    @classmethod
    def _validate_qc_result(
        cls, value: str | float | enum.QualityControlResult | None
    ) -> enum.QualityControlResult:
        """Convert a supplied quality result, defaulting missing values to pending."""
        if value is None:
            return enum.QualityControlResult.PENDING
        return validate_int_enum_value(enum.QualityControlResult, value)  # type: ignore[return-value]

    @field_validator("qc_report", mode="before")
    @classmethod
    def _validate_qc_report(cls, value: Any) -> Any:
        """Parse a JSON string into its value and pass any other value through."""
        if isinstance(value, str):
            return json.loads(value)
        return value

    @field_serializer("qc_result_machine", "qc_result_human", mode="plain")
    def _serialize_qc_result(self, value: enum.QualityControlResult) -> int:
        """Serialize the quality result as its stable integer representation."""
        return value.value

    @computed_field(  # type: ignore[prop-decorator]
        description="The effective quality-control result: the manual (human) assessment when provided (i.e. not PENDING), otherwise the automated (machine) assessment."
    )
    @property
    def qc_result(self) -> enum.QualityControlResult:
        """Return the manual quality result if provided, otherwise the automated one.

        Deliberately not a cached_property: qc_result_human/qc_result_machine are
        mutable after construction (e.g. a manual review added post-creation), and a
        cached value would silently go stale on such mutation, including across
        model_copy(). The computation is trivial, so there is no cost to
        recomputing on every access.
        """
        if self.qc_result_human == enum.QualityControlResult.PENDING:
            return self.qc_result_machine
        return self.qc_result_human

    @staticmethod
    def get_sort_key(instance: "QualityMixin") -> tuple[int, float]:
        """Return the quality-control sort key for an instance.

        The quality result is primary, followed by the optional numeric quality
        result and subsequently score. The qc_result is considered leading as it is
        mandatory, and the qc_score is considered secondary as it is optional and may be
        less reliable.
        """
        return instance.qc_result.get_sort_key(), (
            instance.qc_score if instance.qc_score is not None else float("-inf")
        )


class BaseSeq(Model):
    """Represents a sequence with a validated representation, length, and hash.

    The class includes validation logic to ensure
    consistency between the sequence, its format, length, and derived sequence hash.
    The sequence hash is stored in the id field of the model and is equal to the first
    128 bits of the SHA256 hash of the lower case sequence.

    Model validation: Converts string format names to enum members, normalizes DNA
    sequence casing, removes gaps, and permits only the full IUPAC DNA alphabet.
    It decodes gzip+base64 and reference-free DNA-COMPACT input for validation,
    and re-encodes gzip representations for storage. It derives
    verifiable sequence hashes and lengths and rejects inconsistent or unsupported
    representations. Persisted legacy gapped gzip records retain their historical
    identity metadata. Reference-based encodings are inspected structurally; their
    content, length, and hash must be verified once the reference is available.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="seqs",
        persistable=False,
    )

    SEQ_FORMAT_CODEC_MAP: ClassVar[dict[enum.SeqFormat, type[SeqCodec] | None]] = {
        enum.SeqFormat.HASH_ONLY: None,
        enum.SeqFormat.STR_DNA: None,
        enum.SeqFormat.STR_DNA_INCL_GAP: None,
        enum.SeqFormat.NEXTCLADE: None,
        enum.SeqFormat.STR_DNA_GZB64: GzipSeqCodec,
        enum.SeqFormat.STR_DNA_INCL_GAP_GZB64: GzipSeqCodec,
        enum.SeqFormat.DNA_COMPACT_B64: DnaCompactSeqCodec,
        enum.SeqFormat.DNA_COMPACT_REF_BASED_B64: DnaCompactSeqCodec,
        enum.SeqFormat.JDNA_REF_BASED_B64: JdnaSeqCodec,
    }

    id: UUID | None = Field(
        default=None,
        description="The ID of the sequence, which is equal to its hash code. The hash code is derived as the first 128 bits of the SHA256 hash of the lower case sequence",
    )
    seq: str = Field(
        description="The sequence in the representation defined by seq_format. Plain sequence content is normalized to lower case."
    )
    seq_format: enum.SeqFormat = Field(
        default=enum.SeqFormat.STR_DNA,
        description="The format of the sequence",
    )
    length: int = Field(
        default=0,
        description="The length of the sequence. Derived from the sequence if possible and if the value is set to zero. If set to zero and it is not possible to derive the length, an error is raised.",
        ge=0,
    )

    @field_validator("seq_format", mode="before")
    @classmethod
    def _validate_seq_format(
        cls, value: str | float | enum.SeqFormat
    ) -> enum.SeqFormat:
        """Convert a supplied value to a supported sequence representation format."""
        return validate_int_enum_value(enum.SeqFormat, value)  # type: ignore[return-value]

    @model_validator(mode="after")
    def _validate_model(self) -> Self:
        """Validate the sequence representation, length, and hash.

        Derives the sequence hash as the first 128 bits of the SHA256 hash of the lower
        case sequence, if not provided, or otherwise verifies that it is correctly derived
        if possible. The sequence hash is stored in the id field that must be present in
        the class making use of the mixin.
        """
        seq_hash = self.id
        orig_seq = self.seq
        if self.seq_format in enum.SeqFormatSet.REF_FREE.value:
            computed_length, computed_seq_hash = self._verify_ref_free_seq(orig_seq)
        elif self.seq_format in enum.SeqFormatSet.REF_BASED.value:
            seq_info = self._get_reference_based_seq_info()
            if seq_info.ref_seq_id is None:
                raise ValueError(
                    "Reference-based DNA-COMPACT frame requires a reference"
                )
            if seq_info.length is None or seq_info.seq_id is None:
                raise ValueError("Reference-based frame is missing sequence metadata")
            computed_length = seq_info.length
            computed_seq_hash = seq_info.seq_id
        elif self.seq_format == enum.SeqFormat.NEXTCLADE:
            computed_length, computed_seq_hash = self._get_nextclade_sequence_metadata(
                orig_seq, seq_hash
            )
        elif self.seq_format == enum.SeqFormat.HASH_ONLY:
            computed_length, computed_seq_hash = self._get_hash_only_metadata(seq_hash)
        else:
            raise NotImplementedError(
                f"Sequence format {self.seq_format.value} is not supported for length and hash computation"
            )

        self._set_or_verify_length(computed_length)
        self._set_or_verify_hash(seq_hash, computed_seq_hash)
        return self

    def _verify_ref_free_seq(self, orig_seq: str) -> tuple[int, UUID]:
        """Verify a plain or compressed DNA sequence.

        Returns:
            tuple[int, UUID]: The length of the sequence and its computed hash.
        """
        preserve_legacy_gapped_metadata = False
        if self.seq_format in enum.SeqFormatSet.GZIP_BASE64.value:
            try:
                frame = base64.b64decode(orig_seq.encode("ascii"), validate=True)
            except (UnicodeEncodeError, binascii.Error):
                frame = b""
            if frame.startswith(b"\x1f\x8b"):
                if (
                    self.seq_format == enum.SeqFormat.STR_DNA_INCL_GAP_GZB64
                    and self.id is not None
                ):
                    seq = GzipSeqCodec.decode(
                        frame, max_decoded_length=self.length or None
                    )
                    preserve_legacy_gapped_metadata = self.id == self.get_seq_hash(
                        seq
                    ) and self.length in (0, len(seq))
                    if preserve_legacy_gapped_metadata:
                        normalized_frame = frame
                    else:
                        seq, normalized_frame = GzipSeqCodec.normalize_frame(
                            frame, self.length or None
                        )
                else:
                    seq, normalized_frame = GzipSeqCodec.normalize_frame(
                        frame, self.length or None
                    )
            else:
                seq = orig_seq.lower().replace("-", "")
                normalized_frame = GzipSeqCodec.encode(seq)
            self.seq = base64.b64encode(normalized_frame).decode("ascii")
        elif self.seq_format in enum.SeqFormatSet.REF_FREE_COMPRESSED.value:
            seq = self._decode_sequence()
        elif self.seq_format in enum.SeqFormatSet.UNCOMPRESSED.value:
            seq = orig_seq.lower().replace("-", "")
            self.seq = seq
        else:
            raise ValueError(f"Unsupported sequence format: {self.seq_format.value}")
        self._validate_dna_symbols(
            seq.replace("-", "") if preserve_legacy_gapped_metadata else seq
        )
        return len(seq), self.get_seq_hash(seq)

    def _validate_dna_symbols(self, seq: str) -> None:
        """Reject symbols outside the ungapped IUPAC DNA alphabet."""
        invalid_chars = set(seq) - ALPHABET_SYMBOLS_MAP[Alphabet.DNA_IUPAC]
        if invalid_chars:
            raise ValueError(
                f"Sequence contains invalid characters for {self.seq_format.value} format: {''.join(sorted(invalid_chars))}"
            )

    def _get_reference_based_seq_info(self) -> SeqInfo:
        """Inspect the frame without claiming that decoded content is valid."""
        try:
            frame = base64.b64decode(self.seq.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error) as error:
            raise ValueError("Invalid base64-encoded sequence frame") from error
        codec = self.SEQ_FORMAT_CODEC_MAP[self.seq_format]
        if codec is None:
            raise ValueError(f"No sequence codec for format: {self.seq_format.value}")
        return codec.get_seq_info(frame)

    def get_ref_seq_id(self) -> UUID | None:
        """Return the unverified reference ID embedded in a reference-based frame."""
        if self.seq_format in enum.SeqFormatSet.REF_BASED.value:
            return self._get_reference_based_seq_info().ref_seq_id
        return None

    def _decode_sequence(self, ref_seq: str | None = None) -> str:
        """Decode a base64 sequence frame with the codec for its format.

        Raises:
            ValueError: If the format, base64 data, or sequence frame is invalid.
        """
        codec = self.SEQ_FORMAT_CODEC_MAP[self.seq_format]
        if codec is None:
            raise ValueError(f"No sequence codec for format: {self.seq_format.value}")
        try:
            frame = base64.b64decode(self.seq.encode("ascii"), validate=True)
        except (UnicodeEncodeError, binascii.Error) as error:
            raise ValueError("Invalid base64-encoded sequence frame") from error
        return codec.decode(frame, ref_seq, self.length or None)

    def _get_nextclade_sequence_metadata(
        self, orig_seq: str, seq_hash: UUID | None
    ) -> tuple[int, UUID]:
        """Validate compact NextClade metadata and retain its supplied hash."""
        nextclade_seq: dict[str, Any] = json.loads(orig_seq)
        missing_keys = [
            key for key in NEXTCLADE_REQUIRED_SEQ_KEYS if key not in nextclade_seq
        ]
        if missing_keys:
            raise ValueError(
                f"Missing required NextClade sequence fields: {missing_keys}"
            )
        computed_length = (
            nextclade_seq["alignment_end"] - nextclade_seq["alignment_start"] + 1
        )
        if computed_length <= 0:
            raise ValueError(
                "alignment_end must be greater than or equal to alignment_start"
            )
        if seq_hash is None:
            raise ValueError(
                f"Unable to calculate sequence hash for seq_format {self.seq_format.value}"
            )
        return computed_length, seq_hash

    def _get_hash_only_metadata(self, seq_hash: UUID | None) -> tuple[int, UUID]:
        """Require an existing hash for sequence records without sequence data."""
        if seq_hash is None:
            raise ValueError(
                f"Unable to calculate sequence hash for seq_format {self.seq_format.value}"
            )
        return self.length, seq_hash

    def _set_or_verify_length(self, computed_length: int) -> None:
        """Set an omitted length or reject a mismatch with the computed length."""
        if self.length == 0:
            if computed_length == 0:
                raise ValueError("Unable to calculate sequence length")
            self.length = computed_length
        elif self.length != computed_length:
            raise ValueError(
                f"Provided length does not match computed length: {self.length} != {computed_length}"
            )

    def _set_or_verify_hash(
        self, seq_hash: UUID | None, computed_seq_hash: UUID
    ) -> None:
        """Set an omitted sequence hash or reject a mismatch."""
        if seq_hash is None:
            self.id = computed_seq_hash
        elif seq_hash != computed_seq_hash:
            raise ValueError(
                f"Provided sequence hash, i.e. the id, does not match computed sequence hash for seq_format {self.seq_format.value}: {seq_hash} != {computed_seq_hash}"
            )

    @field_serializer("seq_format")
    def _serialize_seq_format(self, value: enum.SeqFormat) -> int:
        """Serialize the seq_format enum to its integer value."""
        return value.value

    # TODO: adding the serializer gives issues writing as binary to the database, but not adding it may give other issues
    # @field_serializer("seq_hash", mode="plain")
    # def _serialize_seq_hash(self, value: str | bytes) -> str:
    #     if isinstance(value, bytes):
    #         return value.hex()
    #     return value

    def get_nucleotide_seq(self, ref_seq_str: str | None = None) -> str:
        """Return the nucleotide sequence represented by this model.

        Args:
            ref_seq_str: Reference sequence required for reference-based content.

        Returns:
            The sequence as a nucleotide string when the format is directly supported.

        Raises:
            ValueError: If a required reference sequence or valid mutation position is
                missing.
            NotImplementedError: If the sequence format or required NextClade features
                cannot yet be converted.
        """
        if self.seq_format == enum.SeqFormat.HASH_ONLY:
            raise ValueError("Cannot retrieve nucleotide sequence for HASH_ONLY format")
        # Reference-free formats first
        if self.seq_format in enum.SeqFormatSet.UNCOMPRESSED.value:
            return self.seq
        if self.seq_format in enum.SeqFormatSet.REF_FREE_COMPRESSED.value:
            return self._decode_sequence()
        # Reference-based formats from here
        if ref_seq_str is None:
            raise ValueError("Reference sequence string must be provided")
        if self.seq_format in enum.SeqFormatSet.REF_BASED.value:
            ref_seq_str = ref_seq_str.lower().replace("-", "")
            self._validate_dna_symbols(ref_seq_str)
            sequence = self._decode_sequence(ref_seq_str)
            self._validate_dna_symbols(sequence)
            self._set_or_verify_length(len(sequence))
            self._set_or_verify_hash(self.id, self.get_seq_hash(sequence))
            return sequence
        if self.seq_format == enum.SeqFormat.NEXTCLADE:
            # Sequence reconstruction will move to a dedicated NextClade codec.
            # Parse compact NextClade notation for a single sequence
            nextclade_seq: dict[str, Any] = json.loads(self.seq)
            # Derive nucleotide sequence from the reference sequence and the list of mutations
            seq_list = list(ref_seq_str)
            for mutation in nextclade_seq["substitutions"]:
                pos = mutation["pos"] - 1  # Convert to 0-based index
                if pos < 0 or pos >= len(seq_list):
                    raise ValueError(
                        f"Mutation position {mutation['pos']} is out of bounds for reference sequence of length {len(seq_list)}"
                    )
                seq_list[pos] = mutation["alt"]
            # TODO 3268: handle insertions, deletions, alignment start/end and non-ACTGN
            # for deletion in nextclade_seq["deletions"]:
            #     start_pos = deletion["start"] - 1  # Convert to 0-based index
            #     end_pos = deletion["end"] - 1  # Convert to 0-based index
            #     if start_pos < 0 or end_pos >= len(seq_list) or start_pos > end_pos:
            #         raise ValueError(
            #             f"Deletion positions {deletion['start']}-{deletion['end']} are out of bounds or invalid for reference sequence of length {len(seq_list)}"
            #         )
            #     for pos in range(start_pos, end_pos + 1):
            #         seq_list[pos] = "-"
            raise NotImplementedError(
                "Handling of insertions, deletions, alignment start/end and non-ACTGN characters is not implemented yet for getting the nucleotide sequence from NEXTCLADE format"
            )
            return "".join(seq_list)
        raise NotImplementedError(
            f"Getting the nucleotide sequence is not implemented for format {self.seq_format}"
        )

    @staticmethod
    def get_seq_hash(seq: str) -> UUID:
        """Compute a UUID hash for a nucleotide sequence.

        Callers are responsible for normalizing the sequence first.
        """
        return UUID(hashlib.sha256(seq.encode("ascii")).digest()[:16].hex())
