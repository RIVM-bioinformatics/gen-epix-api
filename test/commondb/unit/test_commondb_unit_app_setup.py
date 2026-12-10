"""Verify FastAPI setup preserves caller-owned OpenAPI options."""

from test.util.mock_compat import Mock

from gen_epix.commondb import app_setup


def test_create_fast_api_does_not_mutate_openapi_kwargs(monkeypatch) -> None:
    """Keep both caller-owned OpenAPI mappings unchanged during setup."""
    captured_openapi_kwargs = {}

    def create_custom_openapi_function(get_open_api_kwargs, **kwargs):
        captured_openapi_kwargs.update(get_open_api_kwargs)
        return lambda: {}

    monkeypatch.setattr(
        app_setup, "create_custom_openapi_function", create_custom_openapi_function
    )
    nested_kwargs = {"title": "Test API"}
    update_kwargs = {"get_openapi_kwargs": nested_kwargs, "fix_schema": False}
    app = Mock(cfg={"api": {"default_route": "/v1", "route": {"v1": "/v1"}}})

    app_setup.create_fast_api(
        app=app,
        create_routers_fn=lambda **kwargs: [],
        handle_exception=Mock(),
        debug=True,
        update_openapi_schema=True,
        update_openapi_kwargs=update_kwargs,
    )

    assert update_kwargs == {
        "get_openapi_kwargs": {"title": "Test API"},
        "fix_schema": False,
    }
    assert nested_kwargs == {"title": "Test API"}
    assert "routes" in captured_openapi_kwargs


def test_create_fast_api_answers_validation_error_in_route_with_422() -> None:
    """Turn a ValidationError raised inside a route, e.g. by a command, into 422."""
    from fastapi import APIRouter
    from fastapi.testclient import TestClient
    from pydantic import BaseModel, field_validator

    class _Command(BaseModel):
        ids: list[int]

        @field_validator("ids")
        @classmethod
        def _validate_ids(cls, ids: list[int]) -> list[int]:
            if len(ids) != len(set(ids)):
                raise ValueError("ids must be unique")
            return ids

    router = APIRouter()

    @router.post("/command")
    async def build_command(ids: list[int]) -> list[int]:
        return _Command(ids=ids).ids

    app = Mock(cfg={"api": {"default_route": "/v1", "route": {"v1": "/v1"}}})
    fast_api = app_setup.create_fast_api(
        app=app,
        create_routers_fn=lambda **kwargs: [router],
        handle_exception=Mock(),
        debug=True,
    )
    client = TestClient(fast_api)

    valid_response = client.post("/v1/command", json=[1, 2])
    invalid_response = client.post("/v1/command", json=[1, 1])

    assert valid_response.status_code == 200
    assert invalid_response.status_code == 422
    detail = invalid_response.json()["detail"]
    assert detail[0]["loc"] == ["ids"]
    assert "ids must be unique" in detail[0]["msg"]
    assert "input" not in detail[0]
