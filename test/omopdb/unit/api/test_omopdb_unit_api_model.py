"""Verify OmopDB's permission schema for shared model APIs."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from gen_epix.fastapp.enum import PermissionType
from gen_epix.omopdb.api import model
from gen_epix.omopdb.domain import DOMAIN, command

PERSON_IDS = (UUID(int=1), UUID(int=2))
COHORT_DEFINITION_ID = UUID(int=3)
COHORT_IDS = (UUID(int=4), UUID(int=5))


def test_command_name_enum_matches_domain_commands() -> None:
    """Expose exactly the domain's command names as same-valued members."""
    members = {member.name: member.value for member in model.CommandName}

    assert members == {name: name for name in DOMAIN.command_names}


@pytest.fixture(name="registered_command_name")
def _registered_command_name() -> str:
    """Return a command name registered in the OmopDB domain."""
    return min(DOMAIN.command_names)


@pytest.mark.parametrize("permission_type", list(PermissionType), ids=lambda x: x.name)
def test_api_permission_accepts_valid_values(
    registered_command_name: str, permission_type: PermissionType
) -> None:
    """Build a permission from a valid command name and permission type."""
    permission = model.ApiPermission.model_validate(
        {
            "command_name": registered_command_name,
            "permission_type": permission_type,
        }
    )

    assert permission.command_name == model.CommandName(registered_command_name)
    assert permission.permission_type is permission_type


def test_api_permission_accepts_enum_values_from_json(
    registered_command_name: str,
) -> None:
    """Parse string values to enum members when validating from JSON."""
    permission = model.ApiPermission.model_validate_json(
        f'{{"command_name": "{registered_command_name}", "permission_type": "READ"}}'
    )

    assert permission.command_name is model.CommandName(registered_command_name)
    assert permission.permission_type is PermissionType.READ


@pytest.mark.parametrize(
    "overrides",
    [
        pytest.param({"command_name": "NotACommand"}, id="unknown_command"),
        pytest.param({"command_name": None}, id="none_command"),
        pytest.param({"command_name": ""}, id="empty_command"),
        pytest.param({"permission_type": "NOT_A_TYPE"}, id="unknown_type"),
        pytest.param({"permission_type": None}, id="none_type"),
    ],
)
def test_api_permission_rejects_invalid_values(
    registered_command_name: str, overrides: dict
) -> None:
    """Reject unknown, empty, and null field values."""
    data = {
        "command_name": registered_command_name,
        "permission_type": PermissionType.READ,
    }
    data.update(overrides)

    with pytest.raises(ValidationError):
        model.ApiPermission.model_validate(data)


@pytest.mark.parametrize("missing", ["command_name", "permission_type"])
def test_api_permission_requires_fields(
    registered_command_name: str, missing: str
) -> None:
    """Reject construction when a required field is omitted."""
    data = {
        "command_name": registered_command_name,
        "permission_type": PermissionType.READ,
    }
    del data[missing]

    with pytest.raises(ValidationError):
        model.ApiPermission.model_validate(data)


def test_api_permission_is_frozen(registered_command_name: str) -> None:
    """Disallow mutation of a constructed permission."""
    permission = model.ApiPermission(
        command_name=model.CommandName(registered_command_name),
        permission_type=PermissionType.READ,
    )

    with pytest.raises(ValidationError):
        permission.permission_type = PermissionType.DELETE  # type: ignore[misc]


def test_api_permission_schema_documents_fields() -> None:
    """Expose caller-facing descriptions for both permission fields."""
    schema = model.ApiPermission.model_json_schema()

    assert schema["properties"]["command_name"]["description"] == (
        "Name of the OmopDB command this permission applies to."
    )
    assert schema["properties"]["permission_type"]["description"] == (
        "Operation permitted for the command."
    )


def test_retrieve_persons_by_ids_request_body_parses_uuid_values() -> None:
    request_body = model.RetrievePersonsByIdsRequestBody.model_validate(
        {"person_ids": [str(person_id) for person_id in PERSON_IDS]}
    )

    assert request_body.person_ids == list(PERSON_IDS)


def test_retrieve_persons_by_ids_request_body_accepts_empty_list() -> None:
    request_body = model.RetrievePersonsByIdsRequestBody(person_ids=[])

    assert request_body.person_ids == []


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="missing-person-ids"),
        pytest.param({"person_ids": None}, id="null-person-ids"),
        pytest.param({"person_ids": ["not-a-uuid"]}, id="invalid-person-id"),
    ],
)
def test_retrieve_persons_by_ids_request_body_rejects_invalid_fields(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model.RetrievePersonsByIdsRequestBody.model_validate(payload)


def test_retrieve_specimen_ids_request_body_parses_uuid_values() -> None:
    request_body = model.RetrieveSpecimenIdsByCohortIdsRequestBody.model_validate(
        {
            "cohort_definition_id": str(COHORT_DEFINITION_ID),
            "cohort_ids": [str(cohort_id) for cohort_id in COHORT_IDS],
        }
    )

    assert request_body.cohort_definition_id == COHORT_DEFINITION_ID
    assert request_body.cohort_ids == list(COHORT_IDS)


def test_retrieve_specimen_ids_request_body_accepts_empty_cohort_ids() -> None:
    request_body = model.RetrieveSpecimenIdsByCohortIdsRequestBody(
        cohort_definition_id=COHORT_DEFINITION_ID,
        cohort_ids=[],
    )

    assert request_body.cohort_ids == []


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({"cohort_ids": []}, id="missing-definition-id"),
        pytest.param(
            {"cohort_definition_id": COHORT_DEFINITION_ID}, id="missing-cohort-ids"
        ),
        pytest.param(
            {"cohort_definition_id": "not-a-uuid", "cohort_ids": []},
            id="invalid-definition-id",
        ),
        pytest.param(
            {"cohort_definition_id": COHORT_DEFINITION_ID, "cohort_ids": ["bad"]},
            id="invalid-cohort-id",
        ),
    ],
)
def test_retrieve_specimen_ids_request_body_rejects_invalid_fields(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        model.RetrieveSpecimenIdsByCohortIdsRequestBody.model_validate(payload)


def test_request_body_fields_copy_command_descriptions() -> None:
    assert (
        model.RetrievePersonsByIdsRequestBody.model_fields["person_ids"].description
        == command.RetrievePersonsByIdCommand.model_fields["person_ids"].description
    )
    for field_name in ("cohort_definition_id", "cohort_ids"):
        assert (
            model.RetrieveSpecimenIdsByCohortIdsRequestBody.model_fields[
                field_name
            ].description
            == command.RetrieveSpecimenIdsByCohortIdsCommand.model_fields[
                field_name
            ].description
        )
