"""Verify shared API request and response models."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from gen_epix.commondb.api import model as api_model
from gen_epix.commondb.domain import DOMAIN
from gen_epix.commondb.domain import model as domain_model
from gen_epix.fastapp.enum import LogLevel, PermissionType


def test_command_name_enum_matches_domain_commands() -> None:
    assert {
        name: member.value for name, member in api_model.CommandName.__members__.items()
    } == {name: name for name in DOMAIN.command_names}


@pytest.mark.parametrize(
    "permission_type", list(PermissionType), ids=lambda value: value.name
)
def test_api_permission_accepts_registered_command_and_permission_type(
    permission_type: PermissionType,
) -> None:
    command_name = min(DOMAIN.command_names)

    permission = api_model.ApiPermission.model_validate(
        {
            "command_name": command_name,
            "permission_type": permission_type.value,
        }
    )

    assert permission.command_name is api_model.CommandName[command_name]
    assert permission.permission_type is permission_type


def test_api_permission_rejects_unregistered_command() -> None:
    with pytest.raises(ValidationError):
        api_model.ApiPermission.model_validate(
            {
                "command_name": "not-a-registered-command",
                "permission_type": PermissionType.READ,
            }
        )


def test_health_and_feature_flag_models_validate_values() -> None:
    health = api_model.HealthResponseBody.model_validate({"status": "HEALTHY"})
    feature_flags = api_model.FeatureFlagsResponseBody(
        feature_flags={"case_search": True, "seq_upload": False}
    )

    assert health.status is api_model.HealthStatus.HEALTHY
    assert feature_flags.feature_flags == {
        "case_search": True,
        "seq_upload": False,
    }

    with pytest.raises(ValidationError):
        api_model.HealthResponseBody.model_validate({"status": "UNKNOWN"})


@pytest.mark.parametrize(
    "detail",
    [
        pytest.param("request received", id="text-detail"),
        pytest.param({"request": "received"}, id="structured-detail"),
        pytest.param(None, id="no-detail"),
    ],
)
def test_log_request_validates_external_items(detail: str | dict | None) -> None:
    log_request = api_model.LogRequestBody(
        log_items=[
            api_model.ExternalLogItem(
                level=LogLevel.INFO,
                command_id="cmd-1",
                timestamp="2026-01-01T00:00:00Z",
                software_version="1.0",
                topic="api",
                detail=detail,
            )
        ]
    )

    assert log_request.log_items[0].detail == detail
    assert log_request.log_items[0].duration is None


def test_licenses_response_wraps_package_metadata() -> None:
    package = domain_model.PackageMetadata(name="gen-epix", version="1.0")

    response = api_model.LicensesResponseBody(packages=[package])

    assert response.packages == [package]


def test_add_traces_request_parses_nested_uuid_keys_and_values() -> None:
    object_id = UUID(int=1)
    trace_id = UUID(int=2)
    related_object_id = UUID(int=3)

    request_body = api_model.AddTracesRequestBody.model_validate(
        {
            "traces": {
                str(object_id): {
                    "seqdb_sample_trace": {
                        str(trace_id): str(related_object_id),
                    }
                }
            }
        }
    )

    assert request_body.traces == {
        object_id: {"seqdb_sample_trace": {trace_id: related_object_id}}
    }
