"""
Unit tests for gen_epix.seqdb.domain.model.seq.protocol.Protocol.

Tests cover:
- Construction (happy paths for all ProtocolType values)
- _validate_git_commit_hash
- _validate_git_repository_uri
- _validate_props
- _validate_protocol_type_dependencies
- Serializers (_serialize_protocol_type, _serialize_ref_seq_id)
- derive_id and ID_NAMESPACE (reproducible protocol ids)
- get_set_field (the set field associated with a protocol type)

Note: is_integer_distance and max_stored_distance have no default value in the
Protocol model, so they must be passed explicitly even when None (for non-
SEQ_DISTANCE types). The _minimal_protocol_data helper handles this convention.
"""

import json
from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4, uuid5

import pytest
from pydantic import ValidationError

from gen_epix.seqdb.domain import model
from gen_epix.seqdb.domain.enum import (
    ProtocolType,
    ProtocolTypeSet,
    SeqDistanceType,
    SeqProfileType,
)
from gen_epix.seqdb.domain.model.seq.protocol import Protocol

# ---------------------------------------------------------------------------
# Module-level sample values
# ---------------------------------------------------------------------------

SAMPLE_REF_SEQ_ID: UUID = uuid4()
SAMPLE_LOCUS_SET_ID: UUID = uuid4()
SAMPLE_SEQ_CATEGORY_SET_ID: UUID = uuid4()
_SET_IDS_BY_FIELD: dict[str, UUID] = {
    "ref_seq_id": SAMPLE_REF_SEQ_ID,
    "locus_set_id": SAMPLE_LOCUS_SET_ID,
}

VALID_GIT_HASH: str = "a" * 40
VALID_GIT_URI: str = "https://github.com/example/repo"

_DEFAULT_SEQ_PROFILE_TYPE = SeqProfileType.KMER


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _minimal_protocol_data(protocol_type: ProtocolType) -> dict[str, Any]:
    """Returns the minimal valid field dict for the given protocol_type.

    For non-SEQ_DISTANCE types, is_integer_distance and max_stored_distance
    are explicitly set to None because they have no model-level default.
    """
    data: dict[str, Any] = {
        "code": f"{protocol_type.value}_001",
        "protocol_type": protocol_type,
        "is_integer_distance": None,
        "max_stored_distance": None,
    }
    if protocol_type in ProtocolTypeSet.HAS_REF_SEQ.value:
        data["ref_seq_id"] = SAMPLE_REF_SEQ_ID
    if protocol_type in ProtocolTypeSet.HAS_SEQ_CATEGORY_SET.value:
        data["seq_category_set_id"] = SAMPLE_SEQ_CATEGORY_SET_ID
    if protocol_type in ProtocolTypeSet.HAS_LOCUS_SET.value:
        data["locus_set_id"] = SAMPLE_LOCUS_SET_ID
    if protocol_type in ProtocolTypeSet.SEQ_PROFILE.value:
        data["seq_profile_type"] = _DEFAULT_SEQ_PROFILE_TYPE
    if protocol_type in ProtocolTypeSet.IS_SEQ_DISTANCE.value:
        data["is_integer_distance"] = True
        data["max_stored_distance"] = 100.0
        data["seq_distance_type"] = SeqDistanceType.ALLELE_HAMMING
        data["locus_set_id"] = SAMPLE_LOCUS_SET_ID
    return data


def _make_protocol(**overrides: Any) -> Protocol:
    """Creates a minimal SEQUENCING Protocol, applying any given field overrides."""
    data = _minimal_protocol_data(ProtocolType.SEQUENCING)
    data.update(overrides)
    return Protocol(**data)


# ---------------------------------------------------------------------------
# Happy paths: all ProtocolType values
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolHappyPaths:
    """Valid construction for every ProtocolType."""

    @pytest.mark.parametrize("protocol_type", list(ProtocolType))
    def test_valid_instantiation_for_all_protocol_types(
        self, protocol_type: ProtocolType
    ) -> None:
        data = _minimal_protocol_data(protocol_type)
        protocol = Protocol(**data)
        assert protocol.protocol_type == protocol_type
        assert protocol.code == data["code"]

    def test_optional_metadata_fields_accepted(self) -> None:
        """Optional metadata fields are accepted when all are provided."""
        protocol = _make_protocol(
            name="My Protocol",
            description="A detailed description.",
            git_repository_uri=VALID_GIT_URI,
            git_commit_hash=VALID_GIT_HASH,
            git_commit_tag="v1.0.0",
            valid_start_datetime=datetime(2024, 1, 1, tzinfo=timezone.utc),
            valid_end_datetime=datetime(2025, 1, 1, tzinfo=timezone.utc),
        )
        assert protocol.name == "My Protocol"
        assert protocol.git_commit_hash == VALID_GIT_HASH
        assert protocol.git_commit_tag == "v1.0.0"
        assert protocol.valid_start_datetime == datetime(
            2024, 1, 1, tzinfo=timezone.utc
        )
        assert protocol.valid_end_datetime == datetime(2025, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# _validate_git_commit_hash
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolGitCommitHash:
    """Tests for the git_commit_hash field validator."""

    def test_none_is_accepted(self) -> None:
        protocol = _make_protocol(git_commit_hash=None)
        assert protocol.git_commit_hash is None

    def test_valid_40_char_lowercase_hex(self) -> None:
        protocol = _make_protocol(git_commit_hash=VALID_GIT_HASH)
        assert protocol.git_commit_hash == VALID_GIT_HASH

    def test_valid_40_char_uppercase_hex(self) -> None:
        git_hash = "A" * 40
        protocol = _make_protocol(git_commit_hash=git_hash)
        assert protocol.git_commit_hash == git_hash

    def test_valid_40_char_mixed_hex(self) -> None:
        git_hash = "0123456789abcdefABCDEF0123456789abcdef01"
        protocol = _make_protocol(git_commit_hash=git_hash)
        assert protocol.git_commit_hash == git_hash

    @pytest.mark.parametrize("length", [0, 7, 39])
    def test_hex_wrong_length_raises(self, length: int) -> None:
        # max_length=40 on the field rejects lengths > 40 before the validator;
        # the validator itself rejects lengths != 40.
        with pytest.raises(ValidationError):
            _make_protocol(git_commit_hash="a" * length)

    def test_non_hex_40_char_string_raises(self) -> None:
        with pytest.raises(ValidationError):
            _make_protocol(git_commit_hash="z" * 40)

    def test_hex_string_with_0x_prefix_raises(self) -> None:
        # string.hexdigits does not include 'x', so "0x"-prefixed strings are invalid.
        git_hash = "0x" + "a" * 38
        with pytest.raises(ValidationError):
            _make_protocol(git_commit_hash=git_hash)


# ---------------------------------------------------------------------------
# _validate_git_repository_uri
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolGitRepositoryUri:
    """Tests for the git_repository_uri field validator."""

    def test_none_is_accepted(self) -> None:
        protocol = _make_protocol(git_repository_uri=None)
        assert protocol.git_repository_uri is None

    @pytest.mark.parametrize(
        "uri",
        [
            "https://github.com/example/repo",
            "http://internal.example.com/repo.git",
            "https://gitlab.com/group/subgroup/project",
        ],
    )
    def test_valid_uris_accepted(self, uri: str) -> None:
        protocol = _make_protocol(git_repository_uri=uri)
        assert protocol.git_repository_uri == uri

    @pytest.mark.parametrize(
        "uri",
        [
            "github.com/example/repo",  # no scheme
            "/local/path/to/repo",  # path only, no scheme or netloc
            "://missing-scheme.com/repo",  # empty scheme
        ],
    )
    def test_invalid_uris_raise(self, uri: str) -> None:
        with pytest.raises(ValidationError):
            _make_protocol(git_repository_uri=uri)


# ---------------------------------------------------------------------------
# _validate_props
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolProps:
    """Tests for the props field validator."""

    def test_empty_dict_is_default(self) -> None:
        protocol = _make_protocol()
        assert protocol.props == {}

    def test_dict_with_data_accepted(self) -> None:
        props = {"key": "value", "number": 42}
        protocol = _make_protocol(props=props)
        assert protocol.props == props

    def test_valid_json_string_is_parsed_to_dict(self) -> None:
        props = {"key": "value"}
        protocol = _make_protocol(props=json.dumps(props))
        assert protocol.props == props

    def test_non_dict_non_string_raises(self) -> None:
        with pytest.raises(ValidationError):
            _make_protocol(props=["not", "a", "dict"])

    def test_invalid_json_string_raises(self) -> None:
        with pytest.raises(ValidationError):
            _make_protocol(props="{not valid json")

    def test_dict_at_max_json_length_accepted(self) -> None:
        max_len = Protocol.PROPS_MAX_JSON_LENGTH
        # '{"k": "' = 7 chars, '"}' = 2 chars; fill the remainder with the value
        prefix = '{"k": "'
        suffix = '"}'
        value = "v" * (max_len - len(prefix) - len(suffix))
        props = {"k": value}
        assert len(json.dumps(props)) == max_len
        protocol = _make_protocol(props=props)
        assert protocol.props == props

    def test_dict_exceeding_max_json_length_raises(self) -> None:
        max_len = Protocol.PROPS_MAX_JSON_LENGTH
        # value alone is already longer than max_len, so the full JSON will exceed it
        props = {"key": "x" * max_len}
        with pytest.raises(ValidationError):
            _make_protocol(props=props)

    def test_json_string_exceeding_max_length_raises(self) -> None:
        max_len = Protocol.PROPS_MAX_JSON_LENGTH
        long_json = json.dumps({"key": "x" * max_len})
        assert len(long_json) > max_len
        with pytest.raises(ValidationError):
            _make_protocol(props=long_json)


# ---------------------------------------------------------------------------
# _validate_protocol
# ---------------------------------------------------------------------------

# Tuples of (field_name, protocol_type that requires it) for "missing" tests.
_REQUIRED_FIELD_CASES: list[tuple[str, ProtocolType]] = [
    ("seq_category_set_id", ProtocolType.SEQ_CLASSIFICATION),
    ("seq_profile_type", ProtocolType.SEQ_PROFILE),
    ("seq_distance_type", ProtocolType.SEQ_DISTANCE),
    ("is_integer_distance", ProtocolType.SEQ_DISTANCE),
    ("max_stored_distance", ProtocolType.SEQ_DISTANCE),
]

# Tuples of (field_name, protocol_type that does NOT require it, non-None value)
# for "extra field" tests.
_EXTRA_FIELD_CASES: list[tuple[str, ProtocolType, Any]] = [
    ("ref_seq_id", ProtocolType.SEQUENCING, SAMPLE_REF_SEQ_ID),
    ("seq_category_set_id", ProtocolType.SEQUENCING, SAMPLE_SEQ_CATEGORY_SET_ID),
    ("locus_set_id", ProtocolType.SEQUENCING, SAMPLE_LOCUS_SET_ID),
    ("seq_profile_type", ProtocolType.SEQUENCING, SeqProfileType.SNP),
    ("seq_distance_type", ProtocolType.SEQUENCING, SeqDistanceType.ALLELE_HAMMING),
    ("is_integer_distance", ProtocolType.SEQUENCING, True),
    ("max_stored_distance", ProtocolType.SEQUENCING, 50.0),
]


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolTypeDependencies:
    """Tests for protocol dependency validation and commit-derived IDs."""

    @pytest.mark.parametrize(
        "field_name, protocol_type",
        _REQUIRED_FIELD_CASES,
        ids=[x[0] for x in _REQUIRED_FIELD_CASES],
    )
    def test_missing_required_field_raises(
        self, field_name: str, protocol_type: ProtocolType
    ) -> None:
        """A field required by the protocol_type must not be None."""
        data = _minimal_protocol_data(protocol_type)
        data[field_name] = None
        with pytest.raises(ValidationError):
            Protocol(**data)

    @pytest.mark.parametrize(
        "field_name, protocol_type, value",
        _EXTRA_FIELD_CASES,
        ids=[x[0] for x in _EXTRA_FIELD_CASES],
    )
    def test_extra_field_set_when_not_required_raises(
        self, field_name: str, protocol_type: ProtocolType, value: Any
    ) -> None:
        """A field not required by the protocol_type must be None."""
        data = _minimal_protocol_data(protocol_type)
        data[field_name] = value
        with pytest.raises(ValidationError):
            Protocol(**data)

    @pytest.mark.parametrize(
        "seq_profile_type, expected_set_field",
        [
            (SeqProfileType.ALLELE, "locus_set_id"),
            (SeqProfileType.MLVA, "locus_set_id"),
            (SeqProfileType.LOCUS, "locus_set_id"),
            (SeqProfileType.SNP, "ref_seq_id"),
            (SeqProfileType.KMER, None),
        ],
    )
    def test_profile_set_identifier_requirements_follow_profile_type(
        self, seq_profile_type: SeqProfileType, expected_set_field: str | None
    ) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_PROFILE)
        data["seq_profile_type"] = seq_profile_type

        if expected_set_field is None:
            protocol = Protocol(**data)
            assert protocol.seq_profile_type == seq_profile_type
            return

        with pytest.raises(
            ValidationError,
            match=f"{expected_set_field} must be filled for {seq_profile_type.name} profiles",
        ):
            Protocol(**data)

        data[expected_set_field] = _SET_IDS_BY_FIELD[expected_set_field]
        protocol = Protocol(**data)
        assert (
            getattr(protocol, expected_set_field)
            == _SET_IDS_BY_FIELD[expected_set_field]
        )

    @pytest.mark.parametrize(
        "seq_profile_type, required_set_field, invalid_set_field",
        [
            (SeqProfileType.ALLELE, "locus_set_id", "ref_seq_id"),
            (SeqProfileType.MLVA, "locus_set_id", "ref_seq_id"),
            (SeqProfileType.LOCUS, "locus_set_id", "ref_seq_id"),
            (SeqProfileType.SNP, "ref_seq_id", "locus_set_id"),
            (SeqProfileType.KMER, None, "ref_seq_id"),
            (SeqProfileType.KMER, None, "locus_set_id"),
        ],
    )
    def test_profile_rejects_incompatible_set_identifier(
        self,
        seq_profile_type: SeqProfileType,
        required_set_field: str | None,
        invalid_set_field: str,
    ) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_PROFILE)
        data["seq_profile_type"] = seq_profile_type
        if required_set_field is not None:
            data[required_set_field] = _SET_IDS_BY_FIELD[required_set_field]
        data[invalid_set_field] = _SET_IDS_BY_FIELD[invalid_set_field]

        with pytest.raises(
            ValidationError,
            match=f"{invalid_set_field} must be empty for {seq_profile_type.name} profiles",
        ):
            Protocol(**data)

    @pytest.mark.parametrize(
        "seq_distance_type, expected_profile_type, expected_set_field",
        [
            (
                SeqDistanceType.ALLELE_HAMMING,
                SeqProfileType.ALLELE,
                "locus_set_id",
            ),
            (SeqDistanceType.SNP_HAMMING, SeqProfileType.SNP, "ref_seq_id"),
            (SeqDistanceType.KMER_EUCLIDEAN, SeqProfileType.KMER, None),
            (
                SeqDistanceType.MLVA_HAMMING,
                SeqProfileType.MLVA,
                "locus_set_id",
            ),
            (
                SeqDistanceType.MLVA_EUCLIDEAN,
                SeqProfileType.MLVA,
                "locus_set_id",
            ),
        ],
    )
    def test_distance_set_identifier_requirements_follow_profile_type(
        self,
        seq_distance_type: SeqDistanceType,
        expected_profile_type: SeqProfileType,
        expected_set_field: str | None,
    ) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_DISTANCE)
        data["seq_distance_type"] = seq_distance_type
        data.pop("ref_seq_id", None)
        data.pop("locus_set_id", None)

        if expected_set_field is None:
            protocol = Protocol(**data)
            assert (
                protocol.get_seq_profile_type_for_distance_protocol()
                == expected_profile_type
            )
            return

        with pytest.raises(
            ValidationError,
            match=f"{expected_set_field} must be filled for {expected_profile_type.name} profiles",
        ):
            Protocol(**data)

        data[expected_set_field] = _SET_IDS_BY_FIELD[expected_set_field]
        protocol = Protocol(**data)
        assert (
            protocol.get_seq_profile_type_for_distance_protocol()
            == expected_profile_type
        )
        assert (
            getattr(protocol, expected_set_field)
            == _SET_IDS_BY_FIELD[expected_set_field]
        )

    @pytest.mark.parametrize(
        "seq_distance_type, expected_profile_type, required_set_field, invalid_set_field",
        [
            (
                SeqDistanceType.ALLELE_HAMMING,
                SeqProfileType.ALLELE,
                "locus_set_id",
                "ref_seq_id",
            ),
            (
                SeqDistanceType.SNP_HAMMING,
                SeqProfileType.SNP,
                "ref_seq_id",
                "locus_set_id",
            ),
            (
                SeqDistanceType.KMER_EUCLIDEAN,
                SeqProfileType.KMER,
                None,
                "ref_seq_id",
            ),
            (
                SeqDistanceType.KMER_EUCLIDEAN,
                SeqProfileType.KMER,
                None,
                "locus_set_id",
            ),
            (
                SeqDistanceType.MLVA_HAMMING,
                SeqProfileType.MLVA,
                "locus_set_id",
                "ref_seq_id",
            ),
            (
                SeqDistanceType.MLVA_EUCLIDEAN,
                SeqProfileType.MLVA,
                "locus_set_id",
                "ref_seq_id",
            ),
        ],
    )
    def test_distance_rejects_incompatible_set_identifier(
        self,
        seq_distance_type: SeqDistanceType,
        expected_profile_type: SeqProfileType,
        required_set_field: str | None,
        invalid_set_field: str,
    ) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_DISTANCE)
        data["seq_distance_type"] = seq_distance_type
        data.pop("ref_seq_id", None)
        data.pop("locus_set_id", None)
        if required_set_field is not None:
            data[required_set_field] = _SET_IDS_BY_FIELD[required_set_field]
        data[invalid_set_field] = _SET_IDS_BY_FIELD[invalid_set_field]

        with pytest.raises(
            ValidationError,
            match=f"{invalid_set_field} must be empty for {expected_profile_type.name} profiles",
        ):
            Protocol(**data)


# ---------------------------------------------------------------------------
# Serializers
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolSerializers:
    """Tests for Protocol field serializers."""

    def test_protocol_type_serialized_as_string(self) -> None:
        protocol = _make_protocol()
        dumped = protocol.model_dump(mode="json")
        assert dumped["protocol_type"] == ProtocolType.SEQUENCING.value
        assert isinstance(dumped["protocol_type"], int)

    def test_ref_seq_id_serialized_as_string(self) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_PROFILE)
        data["seq_profile_type"] = SeqProfileType.SNP
        data["ref_seq_id"] = SAMPLE_REF_SEQ_ID
        protocol = Protocol(**data)
        dumped = protocol.model_dump(mode="json")
        assert dumped["ref_seq_id"] == str(SAMPLE_REF_SEQ_ID)
        assert isinstance(dumped["ref_seq_id"], str)

    def test_locus_set_id_serialized_as_string(self) -> None:
        data = _minimal_protocol_data(ProtocolType.SEQ_PROFILE)
        data["seq_profile_type"] = SeqProfileType.ALLELE
        data["locus_set_id"] = SAMPLE_LOCUS_SET_ID
        protocol = Protocol(**data)
        dumped = protocol.model_dump(mode="json")
        assert dumped["locus_set_id"] == str(SAMPLE_LOCUS_SET_ID)
        assert isinstance(dumped["locus_set_id"], str)

    def test_none_ref_seq_id_serialized_as_none(self) -> None:
        protocol = _make_protocol()
        dumped = protocol.model_dump(mode="json")
        assert dumped["ref_seq_id"] is None

    def test_none_locus_set_id_serialized_as_none(self) -> None:
        protocol = _make_protocol()
        dumped = protocol.model_dump(mode="json")
        assert dumped["locus_set_id"] is None


# ---------------------------------------------------------------------------
# derive_id
# ---------------------------------------------------------------------------


@pytest.mark.scenario_ids("TC-SEC-29-03")
class TestProtocolDeriveId:
    """Tests for the reproducible protocol id, Protocol.derive_id."""

    def test_namespace_is_pinned(self) -> None:
        assert Protocol.ID_NAMESPACE == UUID("d77819e2-1cdd-499d-b268-41fd06ecbc5a")

    def test_pinned_example(self) -> None:
        assert Protocol.derive_id(
            VALID_GIT_HASH,
            ProtocolType.ASSEMBLY,
        ) == uuid5(
            Protocol.ID_NAMESPACE,
            f"{VALID_GIT_HASH}.{ProtocolType.ASSEMBLY}.None.None.None.None.None",
        )

    def test_is_uuid5_of_fixed_order_stringified_arguments(self) -> None:
        locus_set_id = UUID("00000000-0000-0000-0000-000000000003")
        name = (
            f"{VALID_GIT_HASH}.{ProtocolType.SEQ_PROFILE}.None.None."
            f"{locus_set_id}.{SeqProfileType.ALLELE}.None"
        )
        assert Protocol.derive_id(
            VALID_GIT_HASH,
            ProtocolType.SEQ_PROFILE,
            locus_set_id=locus_set_id,
            seq_profile_type=SeqProfileType.ALLELE,
        ) == uuid5(Protocol.ID_NAMESPACE, name)

    @pytest.mark.parametrize(
        "protocol_type, kwargs_a, kwargs_b",
        [
            (
                ProtocolType.ASSEMBLY,
                {"protocol_type": ProtocolType.ASSEMBLY},
                {"protocol_type": ProtocolType.SEQUENCING},
            ),
            (
                ProtocolType.ASSEMBLY,
                {"git_commit_hash": "a" * 40},
                {"git_commit_hash": "b" * 40},
            ),
            (
                ProtocolType.ASSEMBLY,
                {"ref_seq_id": UUID("00000000-0000-0000-0000-000000000001")},
                {"ref_seq_id": UUID("00000000-0000-0000-0000-000000000002")},
            ),
            (
                ProtocolType.SEQ_PROFILE,
                {"seq_profile_type": SeqProfileType.ALLELE},
                {"seq_profile_type": SeqProfileType.MLVA},
            ),
            (
                ProtocolType.SEQ_DISTANCE,
                {"seq_distance_type": SeqDistanceType.ALLELE_HAMMING},
                {"seq_distance_type": SeqDistanceType.MLVA_HAMMING},
            ),
        ],
    )
    def test_different_identity_values_give_different_ids(
        self,
        protocol_type: ProtocolType,
        kwargs_a: dict[str, Any],
        kwargs_b: dict[str, Any],
    ) -> None:
        common_kwargs: dict[str, Any] = {
            "protocol_type": protocol_type,
            "git_commit_hash": VALID_GIT_HASH,
        }
        if protocol_type == ProtocolType.SEQ_PROFILE:
            common_kwargs["seq_profile_type"] = SeqProfileType.ALLELE
            common_kwargs["locus_set_id"] = SAMPLE_LOCUS_SET_ID
        if protocol_type == ProtocolType.SEQ_DISTANCE:
            common_kwargs["seq_distance_type"] = SeqDistanceType.ALLELE_HAMMING
            common_kwargs["locus_set_id"] = SAMPLE_LOCUS_SET_ID
        assert Protocol.derive_id(**(common_kwargs | kwargs_a)) != Protocol.derive_id(
            **(common_kwargs | kwargs_b)
        )

    def test_required_dependency_must_be_provided(self) -> None:
        with pytest.raises(ValueError, match="seq_category_set_id must be filled"):
            Protocol.derive_id(VALID_GIT_HASH, ProtocolType.SEQ_CLASSIFICATION)

    def test_incompatible_dependency_must_be_empty(self) -> None:
        with pytest.raises(ValueError, match="seq_profile_type must be empty"):
            Protocol.derive_id(
                VALID_GIT_HASH,
                ProtocolType.SEQUENCING,
                seq_profile_type=SeqProfileType.ALLELE,
            )

    def test_sequence_distance_type_is_required(self) -> None:
        with pytest.raises(ValueError, match="seq_distance_type must be filled"):
            Protocol.derive_id(VALID_GIT_HASH, ProtocolType.SEQ_DISTANCE)

    @pytest.mark.parametrize(
        "protocol_type, profile_field, profile_value, required_set_field",
        [
            (
                ProtocolType.SEQ_PROFILE,
                "seq_profile_type",
                SeqProfileType.ALLELE,
                "locus_set_id",
            ),
            (
                ProtocolType.SEQ_DISTANCE,
                "seq_distance_type",
                SeqDistanceType.ALLELE_HAMMING,
                "locus_set_id",
            ),
        ],
    )
    def test_derive_id_requires_profile_set_identifier(
        self,
        protocol_type: ProtocolType,
        profile_field: str,
        profile_value: SeqProfileType | SeqDistanceType,
        required_set_field: str,
    ) -> None:
        with pytest.raises(ValueError, match=f"{required_set_field} must be filled"):
            kwargs: dict[str, Any] = {profile_field: profile_value}
            Protocol.derive_id(
                VALID_GIT_HASH,
                protocol_type,
                **kwargs,
            )

    @pytest.mark.parametrize(
        "protocol_type, profile_field, profile_value, required_set_field, set_field",
        [
            (
                ProtocolType.SEQ_PROFILE,
                "seq_profile_type",
                SeqProfileType.ALLELE,
                "locus_set_id",
                "ref_seq_id",
            ),
            (
                ProtocolType.SEQ_DISTANCE,
                "seq_distance_type",
                SeqDistanceType.ALLELE_HAMMING,
                "locus_set_id",
                "ref_seq_id",
            ),
        ],
    )
    def test_derive_id_rejects_incompatible_set_identifier(
        self,
        protocol_type: ProtocolType,
        profile_field: str,
        profile_value: SeqProfileType | SeqDistanceType,
        required_set_field: str,
        set_field: str,
    ) -> None:
        with pytest.raises(ValueError, match=f"{set_field} must be empty for ALLELE"):
            kwargs: dict[str, Any] = {
                profile_field: profile_value,
                required_set_field: _SET_IDS_BY_FIELD[required_set_field],
                set_field: _SET_IDS_BY_FIELD[set_field],
            }
            Protocol.derive_id(
                VALID_GIT_HASH,
                protocol_type,
                **kwargs,
            )

    def test_commit_hash_is_required(self) -> None:
        with pytest.raises(ValueError, match="git_commit_hash must be filled"):
            Protocol.derive_id(None, ProtocolType.ASSEMBLY)  # type: ignore[arg-type]

    def test_exported_from_model_package(self) -> None:
        assert model.Protocol.derive_id is Protocol.derive_id

    def test_id_is_derived_when_omitted(self) -> None:
        protocol = _make_protocol(git_commit_hash=VALID_GIT_HASH)

        assert protocol.id == Protocol.derive_id(VALID_GIT_HASH, protocol.protocol_type)

    def test_matching_id_is_accepted(self) -> None:
        expected_id = Protocol.derive_id(VALID_GIT_HASH, ProtocolType.SEQUENCING)

        protocol = _make_protocol(id=expected_id, git_commit_hash=VALID_GIT_HASH)

        assert protocol.id == expected_id

    def test_mismatched_id_is_rejected(self) -> None:
        with pytest.raises(ValidationError, match="must equal the derived ID"):
            _make_protocol(id=uuid4(), git_commit_hash=VALID_GIT_HASH)


# ---------------------------------------------------------------------------
# get_set_field
# ---------------------------------------------------------------------------

_HASH = "5ba7d3295ba7d3295ba7d3295ba7d3295ba7d329"


class TestProtocolGetSetField:
    """Tests for the set a protocol's results are identified by."""

    @pytest.mark.parametrize(
        "protocol_type, seq_profile_type, expected",
        [
            (ProtocolType.SEQ_CLASSIFICATION, None, "seq_category_set_id"),
            (ProtocolType.SEQ_PROFILE, SeqProfileType.ALLELE, "locus_set_id"),
            (ProtocolType.SEQ_PROFILE, SeqProfileType.MLVA, "locus_set_id"),
            (ProtocolType.SEQ_PROFILE, SeqProfileType.LOCUS, "locus_set_id"),
            (ProtocolType.SEQ_PROFILE, SeqProfileType.SNP, "ref_seq_id"),
            (ProtocolType.SEQ_PROFILE, SeqProfileType.KMER, None),
            (ProtocolType.ASSEMBLY, None, None),
            (ProtocolType.AST_PREDICTION, None, None),
        ],
    )
    def test_set_field(
        self,
        protocol_type: ProtocolType,
        seq_profile_type: SeqProfileType | None,
        expected: str | None,
    ) -> None:
        assert Protocol.get_set_field(protocol_type, seq_profile_type) == expected


class TestProtocolCode:
    """Tests that protocol codes remain caller-defined."""

    @pytest.mark.parametrize(
        "code",
        [
            "SEQUENCING.ILLUMINA",
            "caller's code",
            "JUNO_ASSEMBLY.ASSEMBLY.v1.2",
        ],
    )
    def test_code_is_not_interpreted(self, code: str) -> None:
        protocol = _make_protocol(code=code)

        assert protocol.code == code
