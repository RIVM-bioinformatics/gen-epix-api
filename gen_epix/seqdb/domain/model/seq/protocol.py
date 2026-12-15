"""Define seqdb domain models for domain.model.seq.protocol."""

import json
import string
from datetime import UTC, datetime
from enum import IntEnum
from typing import Annotated, Any, ClassVar, Self, cast
from urllib.parse import urlparse
from uuid import UUID, uuid5

from pydantic import Field, field_serializer, field_validator, model_validator

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model import Model
from gen_epix.commondb.domain.model.base import Model, validate_int_enum_value
from gen_epix.fastapp import Entity
from gen_epix.fastapp.domain import Entity, create_keys
from gen_epix.fastapp.domain.util import create_links
from gen_epix.seqdb.domain import enum
from gen_epix.seqdb.domain.enum import (
    ProtocolType,
    ProtocolTypeSet,
    SeqDistanceType,
    SeqProfileType,
)
from gen_epix.seqdb.domain.model.seq.category import SeqCategorySet
from gen_epix.seqdb.domain.model.seq.locus import LocusSet
from gen_epix.seqdb.domain.model.seq.ref_seq import RefSeq


class Protocol(Model):
    """Represents an analytical method for deriving results from source data.

    The class is conceptually polymorphic, with the protocol_type field determining which
    additional fields are required and which results it may be linked to. This design
    allows for a flexible and extensible representation of various analytical protocols
    while maintaining a single model for this type of reference data.

    The Protocol model includes optional fields for linking to Git repositories and
    commits, so that the exact analytical logic can be traced if desired. The protocols
    that have a commit hash, have an ID that is derived from this commit hash and other
    key fields. The ID may therefore not be chosen randomly, and upon protocol creation
    the choice must be made to include a commit hash or not, since protocols without
    one may have a random ID.

    Model validation: Datetimes are normalized to UTC, enum fields accept their
    integer representations, Git references and JSON properties are validated, and
    type-dependent fields must be supplied only for compatible protocol types.
    At the protocol-type level, these fields may be used for the listed types:
    - SEQ_CLASSIFICATION requires seq_category_set_id.
    - SEQ_PROFILE requires seq_profile_type.
    - SEQ_DISTANCE requires seq_distance_type, is_integer_distance and
      max_stored_distance; seq_profile_type is not allowed.
    - ref_seq_id is optional for ASSEMBLY, SEQ_CLASSIFICATION, SEQ_PROFILE and
      SEQ_DISTANCE.
    - locus_set_id is optional for PCR_MEASUREMENT, SEQ_CLASSIFICATION,
      SEQ_PROFILE and SEQ_DISTANCE.
    For SEQ_PROFILE, ALLELE, MLVA and LOCUS profile types require locus_set_id; SNP
    requires ref_seq_id; KMER requires neither. For SEQ_DISTANCE, the same requirements
    apply to the profile type inferred from seq_distance_type.

    Model serialization: Enum fields are emitted as integer values and linked
    reference-sequence and locus-set identifiers are emitted as strings.

    """

    # Namespace of the reproducible protocol ids, see derive_id. Changing it changes
    # every protocol id.
    ID_NAMESPACE: ClassVar[UUID] = UUID("d77819e2-1cdd-499d-b268-41fd06ecbc5a")

    @staticmethod
    def _create_field_description(
        required_protocol_types: frozenset[ProtocolType],
        optional_protocol_types: frozenset[ProtocolType],
    ) -> str:
        """Create a field description from the protocol types that need the field."""
        description = ""
        if required_protocol_types:
            description += (
                "Required for protocols of type "
                + ", ".join(sorted(x.name for x in required_protocol_types))
                + "."
            )
            if optional_protocol_types:
                description += " "
        if optional_protocol_types:
            description += (
                "Optional for protocols of type "
                + ", ".join(sorted(x.name for x in optional_protocol_types))
                + "."
            )
        return description

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="protocols",
        table_name="protocol",
        persistable=True,
        keys=create_keys({1: "code"}),
        links=create_links(
            {
                1: ("ref_seq_id", RefSeq, None),
                2: ("seq_category_set_id", SeqCategorySet, None),
                3: ("locus_set_id", LocusSet, None),
            }
        ),
    )
    # Fields that uniquely identify a protocol if a git_commit_hash is given. Used for deriving its reproducible id.
    ID_FIELD_NAMES: ClassVar[tuple[str, ...]] = (
        "protocol_type",
        "git_commit_hash",
        "ref_seq_id",
        "seq_category_set_id",
        "locus_set_id",
        "seq_profile_type",
        "seq_distance_type",
    )
    # Mapping of fields to the protocol types that either require or optionally have
    # them. Used for validation.
    PROTOCOL_TYPE_FIELD_DEPENDENCIES: ClassVar[
        dict[str, tuple[frozenset[ProtocolType], frozenset[ProtocolType]]]
    ] = {
        "ref_seq_id": (
            ProtocolTypeSet.HAS_REF_SEQ.value,
            ProtocolTypeSet.HAS_OPTIONAL_REF_SEQ.value,
        ),
        "seq_category_set_id": (
            ProtocolTypeSet.HAS_SEQ_CATEGORY_SET.value,
            ProtocolTypeSet.HAS_OPTIONAL_SEQ_CATEGORY_SET.value,
        ),
        "locus_set_id": (
            ProtocolTypeSet.HAS_LOCUS_SET.value,
            ProtocolTypeSet.HAS_OPTIONAL_LOCUS_SET.value,
        ),
        "seq_profile_type": (ProtocolTypeSet.SEQ_PROFILE.value, frozenset()),
        "seq_distance_type": (ProtocolTypeSet.IS_SEQ_DISTANCE.value, frozenset()),
        "is_integer_distance": (ProtocolTypeSet.IS_SEQ_DISTANCE.value, frozenset()),
        "max_stored_distance": (ProtocolTypeSet.IS_SEQ_DISTANCE.value, frozenset()),
    }
    # Map each required set field to the sequence profile types that require it (no optional allowed). Used for validation.
    SEQ_PROFILE_TYPE_FIELD_DEPENDENCIES_MAP: ClassVar[
        dict[str, frozenset[enum.SeqProfileType]]
    ] = {
        "locus_set_id": enum.SeqProfileTypeSet.LOCUS_SET_BASED.value,
        "ref_seq_id": enum.SeqProfileTypeSet.REF_SEQ_BASED.value,
    }
    # CRUD's duplicate-commit key is the first five derive_id identity fields.
    COMMIT_KEY_FIELD_NAMES: ClassVar[tuple[str, ...]] = ID_FIELD_NAMES[:5]
    SEQ_PROFILE_DISTANCE_TYPE_MAP: ClassVar[
        dict[enum.SeqProfileType, enum.SeqDistanceTypeSet]
    ] = {
        enum.SeqProfileType.ALLELE: enum.SeqDistanceTypeSet.ALLELE_PROFILE_BASED,
        enum.SeqProfileType.SNP: enum.SeqDistanceTypeSet.SNP_PROFILE_BASED,
        enum.SeqProfileType.KMER: enum.SeqDistanceTypeSet.KMER_PROFILE_BASED,
        enum.SeqProfileType.MLVA: enum.SeqDistanceTypeSet.MLVA_PROFILE_BASED,
    }
    PROPS_MAX_JSON_LENGTH: ClassVar[int] = 2000

    code: str = Field(
        description="A unique code for the protocol, used for external reference. Any naming conventions for the code are determined by the protocol's owner.",
        max_length=255,
    )
    name: str | None = Field(
        default=None, description="The name of the protocol.", max_length=255
    )

    description: str | None = Field(
        default=None,
        description="A detailed description of the protocol",
        max_length=1000,
    )
    protocol_type: ProtocolType = Field(
        description="The type of the protocol. Determines additional required fields."
    )
    git_repository_uri: str | None = Field(
        default=None,
        description="URI of the Git repository containing the analytical logic for the protocol.",
        max_length=2000,
    )
    git_commit_hash: str | None = Field(
        default=None,
        description="The specific Git commit hash to ensure reproducibility of the protocol execution. Must be a 40-character hexadecimal string.",
        max_length=40,
    )
    git_commit_tag: str | None = Field(
        default=None,
        description="An optional Git tag for easier reference to a specific version of the protocol.",
        max_length=255,
    )
    valid_start_datetime: datetime | None = Field(
        default=None,
        description="The UTC date and time from which the protocol is considered valid.",
    )
    valid_end_datetime: datetime | None = Field(
        default=None,
        description="The UT C date and time until which the protocol is considered valid.",
    )
    ref_seq_id: UUID | None = Field(
        default=None,
        description="The reference sequence used. FOREIGN KEY."
        + _create_field_description(*PROTOCOL_TYPE_FIELD_DEPENDENCIES["ref_seq_id"])
        + " For SEQ_PROFILE and SEQ_DISTANCE, this is required for SNP profiles and "
        "incompatible with other profile types.",
    )
    seq_category_set_id: UUID | None = Field(
        default=None,
        description="The sequence category set used. FOREIGN KEY."
        + _create_field_description(
            *PROTOCOL_TYPE_FIELD_DEPENDENCIES["seq_category_set_id"]
        ),
    )
    locus_set_id: UUID | None = Field(
        default=None,
        description="The locus set used. FOREIGN KEY."
        + _create_field_description(*PROTOCOL_TYPE_FIELD_DEPENDENCIES["locus_set_id"])
        + " For SEQ_PROFILE and SEQ_DISTANCE, this is required for ALLELE, MLVA or "
        "LOCUS profiles and incompatible with other profile types.",
    )
    seq_profile_type: SeqProfileType | None = Field(
        default=None,
        description="The type of sequence profile. "
        + _create_field_description(
            *PROTOCOL_TYPE_FIELD_DEPENDENCIES["seq_profile_type"]
        ),
    )
    seq_distance_type: SeqDistanceType | None = Field(
        default=None,
        description="The type of sequence distance calculation used. "
        + _create_field_description(
            *PROTOCOL_TYPE_FIELD_DEPENDENCIES["seq_distance_type"]
        ),
    )
    is_integer_distance: bool | None = Field(
        default=None,
        description="Whether the sequence distances are integers. "
        + _create_field_description(
            *PROTOCOL_TYPE_FIELD_DEPENDENCIES["is_integer_distance"]
        ),
    )
    max_stored_distance: float | None = Field(
        default=None,
        description="The maximum sequence distance that is guaranteed to be stored. "
        + _create_field_description(
            *PROTOCOL_TYPE_FIELD_DEPENDENCIES["max_stored_distance"]
        ),
    )
    props: dict[str, Any] = Field(
        default_factory=dict,
        description="A dictionary of additional properties specific to the protocol. Must be JSON-serializable. Can also be passed as a JSON string.",
    )

    @staticmethod
    def derive_id(
        git_commit_hash: str,
        protocol_type: ProtocolType,
        seq_profile_type: SeqProfileType | None = None,
        seq_distance_type: SeqDistanceType | None = None,
        ref_seq_id: UUID | None = None,
        locus_set_id: UUID | None = None,
        seq_category_set_id: UUID | None = None,
    ) -> UUID:
        """Return the reproducible id of a commit-derived protocol.

        The id is the uuid5 of the dot-delimited string representations of the
        arguments, in signature order, in ID_NAMESPACE.

        Args:
            git_commit_hash: The commit hash identifying the protocol version.
            protocol_type: The type of protocol.
            ref_seq_id: The reference sequence used, if any.
            seq_category_set_id: The sequence category set used, if any.
            locus_set_id: The locus set used, if any.
            seq_profile_type: The sequence profile type, if any.
            seq_distance_type: The sequence distance type, if any.

        Returns:
            The id derived from the protocol fields.

        Raises:
            ValueError: If the commit hash is missing or the fields are incompatible
            with the protocol or profile type.
        """
        if git_commit_hash is None:
            raise ValueError("git_commit_hash must be filled to derive a protocol id.")
        values = {
            "ref_seq_id": ref_seq_id,
            "seq_category_set_id": seq_category_set_id,
            "locus_set_id": locus_set_id,
            "seq_profile_type": seq_profile_type,
            "seq_distance_type": seq_distance_type,
        }
        Protocol._validate_protocol_type_dependency_values(protocol_type, values)
        name = ".".join(
            str(value)
            for value in (
                git_commit_hash,
                protocol_type,
                ref_seq_id,
                seq_category_set_id,
                locus_set_id,
                seq_profile_type,
                seq_distance_type,
            )
        )
        return uuid5(Protocol.ID_NAMESPACE, name)

    @staticmethod
    def _validate_protocol_type_dependency_values(
        protocol_type: ProtocolType, field_values: dict[str, Any]
    ) -> None:
        """Validate fields required or permitted by protocol and profile types."""
        for field_name, (
            required_protocol_types,
            optional_protocol_types,
        ) in Protocol.PROTOCOL_TYPE_FIELD_DEPENDENCIES.items():
            if field_name not in field_values:
                continue
            field_value = field_values[field_name]
            if protocol_type in required_protocol_types:
                if field_value is None:
                    raise ValueError(
                        f"{field_name} must be filled for {protocol_type.name} protocols."
                    )
                continue
            if protocol_type in optional_protocol_types:
                continue
            if field_value is not None:
                raise ValueError(
                    f"{field_name} must be empty for non-{protocol_type.name} protocols."
                )
        Protocol._validate_profile_set_field_dependencies(protocol_type, field_values)

    @staticmethod
    def _validate_profile_set_field_dependencies(
        protocol_type: ProtocolType, field_values: dict[str, Any]
    ) -> None:
        """Validate the set fields required by a profile's representation."""
        if protocol_type == ProtocolType.SEQ_PROFILE:
            seq_profile_type_value = field_values.get("seq_profile_type")
            if not isinstance(seq_profile_type_value, SeqProfileType):
                raise ValueError("seq_profile_type must be a valid profile type.")
            seq_profile_type = seq_profile_type_value
        elif protocol_type == ProtocolType.SEQ_DISTANCE:
            seq_profile_type = Protocol._get_seq_profile_type_for_distance_type(
                field_values.get("seq_distance_type")
            )
        else:
            return

        for (
            field_name,
            profile_types,
        ) in Protocol.SEQ_PROFILE_TYPE_FIELD_DEPENDENCIES_MAP.items():
            field_value = field_values.get(field_name)
            if seq_profile_type in profile_types and field_value is None:
                raise ValueError(
                    f"{field_name} must be filled for {seq_profile_type.name} profiles."
                )
            if seq_profile_type not in profile_types and field_value is not None:
                raise ValueError(
                    f"{field_name} must be empty for {seq_profile_type.name} profiles."
                )

    @staticmethod
    def get_set_field(
        protocol_type: ProtocolType, seq_profile_type: SeqProfileType | None
    ) -> str | None:
        """Return the set field that identifies a protocol's results.

        It is the set the protocol's results are expressed against: the seq category set
        of a classification, the locus set of a locus-based profile and the reference
        sequence of a reference-based profile. Other protocol types are identified without
        a set.

        Args:
            protocol_type: The protocol type.
            seq_profile_type: The profile type, for a SEQ_PROFILE protocol.

        Returns:
            ``seq_category_set_id``, ``locus_set_id``, ``ref_seq_id`` or None.
        """
        if protocol_type == ProtocolType.SEQ_CLASSIFICATION:
            return "seq_category_set_id"
        if protocol_type == ProtocolType.SEQ_PROFILE:
            if seq_profile_type in enum.SeqProfileTypeSet.LOCUS_SET_BASED.value:
                return "locus_set_id"
            if seq_profile_type in enum.SeqProfileTypeSet.REF_SEQ_BASED.value:
                return "ref_seq_id"
        return None

    @field_validator("valid_start_datetime", "valid_end_datetime", mode="before")
    @classmethod
    def _validate_datetime_to_utc(cls, value: str | datetime | None) -> datetime | None:
        """Parses datetime strings and converts timezone-aware values to UTC."""
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value.tzinfo is not None:
            value = value.astimezone(UTC)
        return value

    @field_validator("protocol_type", mode="before")
    @classmethod
    def _validate_protocol_type(cls, value: str | float | ProtocolType) -> ProtocolType:
        """Normalize the protocol type from its accepted enum representation."""
        return validate_int_enum_value(ProtocolType, value)  # type: ignore[return-value]

    @field_validator("git_commit_hash", mode="after")
    @classmethod
    def _validate_git_commit_hash(cls, value: str | None) -> str | None:
        """Validates the git_commit_hash."""
        if value is None:
            return value
        if not all(x in string.hexdigits for x in value):
            raise ValueError("git_commit_hash must be a valid hexadecimal string.")
        if len(value) != 40:
            raise ValueError("git_commit_hash must be 40 characters long.")
        return value

    @field_validator("git_repository_uri", mode="after")
    @classmethod
    def _validate_git_repository_uri(cls, value: str | None) -> str | None:
        """Validates the git_repository_uri."""
        if value is None:
            return None
        parsed_uri = urlparse(value)
        if not all([parsed_uri.scheme, parsed_uri.netloc]):
            raise ValueError("git_repository_uri must be a valid URI.")
        return value

    @field_validator("seq_profile_type", mode="before")
    @classmethod
    def _validate_seq_profile_type(
        cls, value: str | float | SeqProfileType | None
    ) -> SeqProfileType | None:
        """Normalize the optional sequence-profile type from its enum representation."""
        if value is None:
            return None
        return validate_int_enum_value(SeqProfileType, value)  # type: ignore[return-value]

    @field_validator("seq_distance_type", mode="before")
    @classmethod
    def _validate_seq_distance_type(
        cls, value: str | float | SeqDistanceType | None
    ) -> SeqDistanceType | None:
        """Normalize the optional sequence-distance type from its enum representation."""
        if value is None:
            return None
        return validate_int_enum_value(SeqDistanceType, value)  # type: ignore[return-value]

    @field_validator("props", mode="before")
    @classmethod
    def _validate_props(cls, value: dict[str, Any] | str) -> dict[str, Any]:
        """Normalize JSON properties and enforce their serialized length limit."""
        if isinstance(value, str):
            if len(value) > cls.PROPS_MAX_JSON_LENGTH:
                raise ValueError(
                    f"props JSON string must not exceed {cls.PROPS_MAX_JSON_LENGTH} characters."
                )
            return json.loads(value)
        if not isinstance(value, dict):
            raise ValueError("props must be a dictionary.")
        json_repr = json.dumps(value)
        if len(json_repr) > cls.PROPS_MAX_JSON_LENGTH:
            raise ValueError(
                f"props JSON representation must not exceed {cls.PROPS_MAX_JSON_LENGTH} characters."
            )
        return value

    @model_validator(mode="after")
    def _validate_protocol(self) -> Self:
        """Add/verify derived ID, and check field correspondence."""
        # Add derived ID
        unresolved_set_id = any(
            getattr(self, set_id_field) == NULL_ID
            and getattr(self, set_code_field) is not None
            for set_id_field, set_code_field in getattr(
                self, "SET_CODE_FIELDS", {}
            ).items()
        )
        if self.git_commit_hash is not None and not unresolved_set_id:
            derived_id = self.derive_id(
                self.git_commit_hash,
                self.protocol_type,
                seq_profile_type=self.seq_profile_type,
                seq_distance_type=self.seq_distance_type,
                ref_seq_id=self.ref_seq_id,
                locus_set_id=self.locus_set_id,
                seq_category_set_id=self.seq_category_set_id,
            )
            if self.id in (None, NULL_ID):
                self.id = derived_id
            elif self.id != derived_id:
                raise ValueError(
                    "ID must equal the derived ID based on protocol type and git commit hash."
                )
        # Verify field correspondence based on protocol type dependencies
        for field_name, (
            mandatory,
            optional,
        ) in self.PROTOCOL_TYPE_FIELD_DEPENDENCIES.items():
            field_value = getattr(self, field_name)
            if self.protocol_type in mandatory:
                if field_value is None:
                    raise ValueError(
                        f"{field_name} must be filled for "
                        f"{self.protocol_type.name} protocols."
                    )
            elif self.protocol_type not in optional and field_value is not None:
                raise ValueError(
                    f"{field_name} must be empty for non-"
                    f"{self.protocol_type.name} protocols."
                )
        if self.protocol_type not in (
            ProtocolType.SEQ_PROFILE,
            ProtocolType.SEQ_DISTANCE,
        ):
            # Nothing left to check
            return self
        if self.protocol_type == ProtocolType.SEQ_DISTANCE:
            seq_profile_type = self.get_seq_profile_type_for_distance_protocol()
        else:
            seq_profile_type = cast(SeqProfileType, self.seq_profile_type)
        for (
            field_name,
            mandatory2,
        ) in self.SEQ_PROFILE_TYPE_FIELD_DEPENDENCIES_MAP.items():
            field_value = getattr(self, field_name)
            if seq_profile_type in mandatory2 and field_value is None:
                raise ValueError(
                    f"{field_name} must be filled for {seq_profile_type.name} profiles."
                )
            if seq_profile_type not in mandatory2 and field_value is not None:
                raise ValueError(
                    f"{field_name} must be empty for {seq_profile_type.name} profiles."
                )
        return self

    @field_serializer(
        "protocol_type", "seq_profile_type", "seq_distance_type", mode="plain"
    )
    def _serialize_int_enums(self, value: IntEnum | None) -> int | None:
        """Serializes the IntEnums to their int value."""
        if value is None:
            return None
        return value.value

    @field_serializer("ref_seq_id", "locus_set_id", mode="plain")
    def _serialize_ref_seq_id(self, value: UUID | None) -> str | None:
        """Serializes UUID fields as strings. If the value is None, it returns None."""
        if value is not None:
            return str(value)
        return value

    def get_seq_profile_type_for_distance_protocol(
        self,
    ) -> SeqProfileType:
        """Return the sequence-profile type used by this distance protocol.

        Returns:
            The profile type associated with this protocol's distance type.

        Raises:
            ValueError: If this is not a distance protocol or its distance type has no
                associated profile type.
        """
        if self.protocol_type not in ProtocolTypeSet.IS_SEQ_DISTANCE.value:
            raise ValueError(
                f"Protocol type {self.protocol_type} is not a sequence distance protocol, cannot determine SeqProfileType."
            )
        return self._get_seq_profile_type_for_distance_type(self.seq_distance_type)

    @staticmethod
    def _get_seq_profile_type_for_distance_type(
        seq_distance_type: SeqDistanceType | None,
    ) -> SeqProfileType:
        """Map a distance algorithm to its associated sequence-profile type."""
        for (
            profile_type,
            seq_distance_type_set,
        ) in Protocol.SEQ_PROFILE_DISTANCE_TYPE_MAP.items():
            if seq_distance_type in seq_distance_type_set.value:
                return profile_type
        raise ValueError(
            f"Unable to determine SeqProfileType for SeqDistanceType {seq_distance_type}"
        )


class HasProtocolMixin:
    """Encapsulates protocol relationship fields for a model.

    It provides a protocol_id field and a method to retrieve the associated
    Protocol.
    """

    # Annotation-only: an assigned Field lingers as class attr -> pydantic shadow warning
    protocol_id: Annotated[
        UUID,
        Field(description="The ID of the associated protocol. FOREIGN KEY."),
    ]
    protocol: Annotated[
        Protocol | None,
        Field(default=None, description="The associated protocol."),
    ]


class ProtocolSet(Model):
    """Represents a set of protocols relevant to an analysis or application."""

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="protocol_sets",
        table_name="protocol_set",
        persistable=True,
        keys=create_keys({1: "code", 2: "name"}),
    )

    code: str = Field(description="The code of the protocol set", max_length=255)
    name: str = Field(description="The name of the protocol set", max_length=255)


class ProtocolSetMember(Model):
    """Represents a protocol's membership in a protocol set.

    Membership links protocols to sets so they can be grouped by shared
    characteristics or purposes.
    """

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="protocol_set_members",
        table_name="protocol_set_member",
        persistable=True,
        keys=create_keys({1: ("protocol_set_id", "protocol_id")}),
        links=create_links(
            {
                1: ("protocol_set_id", ProtocolSet, "protocol_set"),
                2: ("protocol_id", Protocol, "protocol"),
            }
        ),
    )
    protocol_set_id: UUID = Field(
        description="The ID of the protocol set. FOREIGN KEY."
    )
    protocol_set: ProtocolSet | None = Field(
        default=None, description="The protocol set."
    )
    protocol_id: UUID = Field(description="The ID of the protocol. FOREIGN KEY.")
    protocol: Protocol | None = Field(default=None, description="The protocol.")
