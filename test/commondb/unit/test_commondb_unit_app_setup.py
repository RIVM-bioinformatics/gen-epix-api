"""Verify FastAPI setup: OpenAPI options, validation errors and response headers."""

import asyncio
import copy

import pytest

from gen_epix.commondb import app_setup
from test.util.mock_compat import Mock


def test_create_fast_api_logs_shutdown_when_lifespan_exits_with_error() -> None:
    """Log the shutdown event when the lifespan exits exceptionally."""
    app = Mock(cfg={"api": {"default_route": "/v1", "route": {"v1": "/v1"}}})
    setup_logger = Mock()
    fast_api = app_setup.create_fast_api(
        app=app,
        create_routers_fn=lambda **kwargs: [],
        handle_exception=Mock(),
        setup_logger=setup_logger,
        debug=True,
    )

    async def fail_during_lifespan() -> None:
        async with fast_api.router.lifespan_context(fast_api):
            raise RuntimeError("lifespan failed")

    lifespan = fail_during_lifespan()
    with pytest.raises(RuntimeError, match="lifespan failed"):
        asyncio.run(lifespan)

    assert setup_logger.info.call_count == 2
    assert app.create_log_message.call_args_list[-1].args[1] == {
        "status": "STOPPING_APP"
    }


def test_create_fast_api_does_not_mutate_openapi_kwargs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep both caller-owned OpenAPI mappings unchanged during setup."""
    captured_openapi_kwargs = {}

    def create_custom_openapi_function(get_open_api_kwargs, **kwargs):
        captured_openapi_kwargs.update(get_open_api_kwargs)
        return dict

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


@pytest.mark.parametrize(
    ("path", "header_block"),
    [
        ("/v1/ping", "general"),
        ("/docs", "openapi"),
        ("/redoc", "openapi"),
        ("/docs/oauth2-redirect", "auth"),
    ],
)
def test_create_fast_api_sends_default_cache_control_under_its_standard_name(
    monkeypatch: pytest.MonkeyPatch, path: str, header_block: str
) -> None:
    """Send the default no-cache, no-store policy as a Cache-Control header.

    A header block key is sent as the header name, so a key spelled
    "CacheControl" reached clients as an unknown "cachecontrol" header that
    browsers and proxies ignore.
    """
    from fastapi import APIRouter
    from fastapi.testclient import TestClient

    from gen_epix.commondb.config.cfg import AppCfg

    monkeypatch.setenv("RATELIMIT_ENABLED", "0")
    router = APIRouter()

    @router.get("/ping")
    async def ping() -> dict[str, bool]:
        return {"ok": True}

    http_header = copy.deepcopy(AppCfg.DEFAULT_SETTINGS["api"]["http_header"])
    app = Mock(
        cfg={
            "api": {
                "default_route": "/v1",
                "route": {"v1": "/v1"},
                "http_header": http_header,
            }
        }
    )
    fast_api = app_setup.create_fast_api(
        app=app,
        create_routers_fn=lambda **kwargs: [router],
        handle_exception=Mock(),
        debug=False,
    )

    response = TestClient(fast_api).get(path)

    assert response.status_code == 200
    assert response.headers.get_list("cache-control") == ["no-cache, no-store"]
    assert "cachecontrol" not in response.headers
    for name, value in http_header[header_block].items():
        assert response.headers.get_list(name) == [value], name
