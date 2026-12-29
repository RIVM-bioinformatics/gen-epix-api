# pylint: disable=too-many-lines,duplicate-code
# The client tests keep independent payload fixtures alongside behavior assertions.
"""Unit tests for FastApp's remote client."""

from __future__ import annotations

import json as json_module
import logging
import traceback
from typing import Any, Callable, ClassVar, cast
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import Field

from gen_epix.fastapp.app import App
from gen_epix.fastapp.client import Client, RetryPolicy
from gen_epix.fastapp.domain.domain import Domain
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.fastapp.domain.util import create_keys
from gen_epix.fastapp.enum import (
    CrudOperation,
    EventTiming,
    HttpMethod,
    HttpProtocol,
    StringCasing,
)
from gen_epix.fastapp.exc import AuthException, RemoteServiceError, ServiceException
from gen_epix.fastapp.model import Command, CrudCommand, Model, Policy

from ...util.mock_compat import Mock, patch

# Helpers and dummies for testing


class DummyEntity:  # pylint: disable=too-few-public-methods
    """Provide the entity naming behavior expected by route generation."""

    @staticmethod
    def get_name_by_casing(_casing: StringCasing, is_plural: bool) -> str:
        """Return the dummy entity's configured name."""
        return "dummy_models" if is_plural else "dummy_model"


class DummyModel(Model):
    """Minimal model used by client tests."""

    id: UUID | None = None
    name: str | None = None

    ENTITY: ClassVar = Entity(
        snake_case_plural_name="dummy_models",
        table_name="dummy_model",
        persistable=True,
        keys=create_keys({1: "id"}),
    )


class DummyQueryFilter(Model):
    """Minimal query filter used by client tests."""

    q: str


class DummyCrud(CrudCommand):
    """CRUD command with configurable client payload fields."""

    NAME = "DummyCrud"
    MODEL_CLASS = DummyModel

    # Pydantic fields
    operation: CrudOperation
    objs: DummyModel | list[DummyModel] | None = None  # type: ignore[assignment]
    obj_ids: UUID | list[UUID] | None = None  # type: ignore[assignment]
    query_filter: DummyQueryFilter | None = None  # type: ignore[assignment]
    props: dict[str, Any] = Field(default_factory=dict)


class DummyCmd(Command):
    """Minimal non-CRUD command used by client tests."""

    NAME = "DummyCmd"


class UnsupportedModel:  # pylint: disable=too-few-public-methods
    """Non-Pydantic model used to validate route-generation errors."""

    # Not a Pydantic model, but needs ENTITY for route generation
    ENTITY: ClassVar[DummyEntity] = DummyEntity()


class UnsupportedCrud(CrudCommand):
    """CRUD command for an unsupported model type."""

    NAME = "UnsupportedCrud"
    MODEL_CLASS = UnsupportedModel  # type: ignore[assignment]

    # Pydantic fields
    operation: CrudOperation
    objs: Any | None = None
    obj_ids: UUID | list[UUID] | None = None  # type: ignore[assignment]
    query_filter: Any | None = None
    props: dict[str, Any] = Field(default_factory=dict)


class FakeResponse:
    """HTTP response double for client request tests."""

    def __init__(self, status_code: int = 200, payload: Any = None) -> None:
        """Initialize a response with a status and serializable payload."""
        self.status_code = status_code
        self._payload = payload
        self.encoding = "utf-8"

    @property
    def content(self) -> bytes:
        """Return the payload encoded as JSON bytes."""
        return json_module.dumps(self._payload).encode(self.encoding)

    def raise_for_status(self) -> None:
        """Raise an HTTP error for unsuccessful response statuses."""
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                "error",
                request=Mock(),
                response=Mock(status_code=self.status_code),
            )


class FakeClient:
    """HTTP client double that records the most recent request."""

    # Class-level state to be controlled from tests
    next_response: FakeResponse = FakeResponse()
    last_request: dict[str, Any] = {}
    last_verify: Any | None = None
    last_timeout: Any | None = None

    def __init__(self, verify: Any, timeout: Any) -> None:
        """Record client setup options."""
        type(self).last_verify = verify
        type(self).last_timeout = timeout

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # type: ignore[no-untyped-def]
        """Exit the client context without suppressing exceptions."""
        return None

    def get(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> FakeResponse:
        """Record a GET request and return the configured response."""
        type(self).last_request = {
            "method": "GET",
            "url": url,
            "headers": headers,
            "params": params,
        }
        return type(self).next_response

    def post(
        self, url: str, json: Any = None, headers: dict[str, str] | None = None
    ) -> FakeResponse:
        """Record a POST request and return the configured response."""
        type(self).last_request = {
            "method": "POST",
            "url": url,
            "headers": headers,
            "json": json,
        }
        return type(self).next_response

    def put(
        self, url: str, json: Any = None, headers: dict[str, str] | None = None
    ) -> FakeResponse:
        """Record a PUT request and return the configured response."""
        type(self).last_request = {
            "method": "PUT",
            "url": url,
            "headers": headers,
            "json": json,
        }
        return type(self).next_response

    def delete(
        self,
        url: str,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
    ) -> FakeResponse:
        """Record a DELETE request and return the configured response."""
        type(self).last_request = {
            "method": "DELETE",
            "url": url,
            "headers": headers,
            "params": params,
        }
        return type(self).next_response


def set_fake_response(payload: Any, status_code: int = 200) -> None:
    """Configure the response used by the fake HTTP client."""
    FakeClient.next_response = FakeResponse(status_code=status_code, payload=payload)
    FakeClient.last_request = {}


class BaseClientTestCase:
    """Set up and tear down a patched Client for test subclasses."""

    _app_init_patcher: Any
    _ssl_patcher: Any
    domain: Domain
    app: Client

    def setup_method(self) -> None:
        """Patch app initialization and construct a predictable client."""

        # Patch App.__init__ to avoid side-effects and set required attributes
        def _fake_app_init(self: Any, domain: Domain, **_kwargs: Any) -> None:
            setattr(self, "_domain", domain)
            setattr(self, "_logger", None)  # ensure __del__ can safely access

        self._app_init_patcher = patch(
            "gen_epix.fastapp.client.App.__init__", _fake_app_init
        )
        self._app_init_patcher.start()

        # Patch create_ssl_context to predictable value
        self._ssl_patcher = patch(
            "gen_epix.fastapp.client.create_ssl_context", return_value="SSLCTX"
        )
        self._ssl_patcher.start()

        # Domain stub
        self.domain = cast(Domain, Mock(spec=Domain))
        self.domain.crud_commands = []  # type: ignore[assignment,misc]

        # Instance under test
        self.app = Client(
            domain=self.domain,
            host="example.org",
            port=8000,
            protocol=HttpProtocol.HTTP,
            default_route_prefix="/",
            default_headers={"Content-Type": "application/json", "X-Test": "1"},
            add_generated_crud_route_handlers=False,
        )

    def teardown_method(self) -> None:
        """Stop the patches installed by setup_method."""
        self._app_init_patcher.stop()
        self._ssl_patcher.stop()

    # Utilities
    def register_route_for(
        self, cmd_class: type[Command], route: str = "endpoint"
    ) -> str:
        """Register a test route with host and prefix enabled."""
        return self.app.register_route(cmd_class, route, add_host=True, add_prefix=True)


@pytest.mark.scenario_ids("TC-SEC-28-06")
class TestInitAndProperties(BaseClientTestCase):
    """Test client configuration and exposed properties."""

    def test_protocol_property_accepts_enum_and_string(self) -> None:
        """Accept protocol values as either enum members or strings."""
        # Protocol as enum
        app_enum = Client(
            domain=self.domain,
            host="example.org",
            port=8000,
            protocol=HttpProtocol.HTTPS,
            add_generated_crud_route_handlers=False,
        )
        assert app_enum.protocol == HttpProtocol.HTTPS

        # Protocol as string (lowercase)
        app_str = Client(
            domain=self.domain,
            host="example.org",
            port=8000,
            protocol="https",
            add_generated_crud_route_handlers=False,
        )
        assert app_str.protocol == HttpProtocol.HTTPS

    def test_properties_and_host_url(self) -> None:
        """Expose configured connection properties and build host URLs."""
        # Create input
        # ... already created in setup_method ...

        # Set up mocks: none

        # Execute
        host: str = self.app.host
        port: int | None = self.app.port
        protocol: HttpProtocol | str = self.app._protocol  # pylint: disable=protected-access
        host_url: str = self.app.host_url
        ssl_context: Any = self.app.ssl_context

        # Verify
        assert host == "example.org"
        assert port == 8000
        assert protocol == HttpProtocol.HTTP
        assert host_url == "http://example.org:8000"
        assert ssl_context is False

        # With no port
        other = Client(
            self.domain,
            "example.org",
            None,
            protocol=HttpProtocol.HTTPS,
            add_generated_crud_route_handlers=False,
        )
        assert other.host_url == "https://example.org"

    def test_register_policy_and_unregister_policy_raise(self) -> None:
        """Reject policy registration and removal on a remote client."""
        # Create input
        policy: Policy = cast(Policy, Mock(spec=Policy))

        # Set up mocks: none

        # Execute/Verify
        with pytest.raises(ServiceException):
            self.app.register_policy(DummyCmd, policy, timing=EventTiming.BEFORE)
        with pytest.raises(ServiceException):
            self.app.unregister_policy(DummyCmd, policy, timing=EventTiming.BEFORE)


@pytest.mark.scenario_ids("TC-SEC-28-06")
class TestRouteRegistration(BaseClientTestCase):
    """Test remote route registration and lookup."""

    def test_register_route_and_get_route(self) -> None:
        """Register a route and retrieve it using a command instance."""
        # Create input
        cmd = DummyCmd()

        # Set up mocks: none

        # Execute
        route: str = self.register_route_for(DummyCmd, "endpoint")

        # Verify
        assert route == "http://example.org:8000/endpoint"
        got = self.app.get_route(cmd)
        assert got == route

    def test_register_route_without_host_or_prefix(self) -> None:
        """Register a relative route without adding host or prefix."""
        # Create input
        # Set up mocks: none

        # Execute
        route: str = self.app.register_route(
            DummyCmd, "endpoint", add_host=False, add_prefix=False
        )

        # Verify
        assert route == "/endpoint"
        assert self.app.get_route(DummyCmd()) == "/endpoint"

    def test_register_route_preserves_an_existing_leading_slash(self) -> None:
        """Avoid adding a second slash to an already-prefixed route."""
        route = self.app.register_route(
            DummyCmd, "/endpoint", add_host=False, add_prefix=False
        )

        assert route == "/endpoint"

    def test_register_route_duplicate_raises(self) -> None:
        """Reject a second route registration for the same command."""
        # Create input
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks: none

        # Execute/Verify
        with pytest.raises(ServiceException):
            self.register_route_for(DummyCmd, "endpoint2")

    def test_unregister_route_and_missing(self) -> None:
        """Remove a route and report missing registrations."""
        # Create input
        # Set up mocks: none

        # Execute/Verify missing
        with pytest.raises(ServiceException):
            self.app.unregister_route(DummyCmd)

        # Execute present
        self.register_route_for(DummyCmd, "endpoint")
        self.app.unregister_route(DummyCmd)

        # Verify removed
        command = DummyCmd()
        with pytest.raises(NotImplementedError):
            self.app.get_route(command)

    def test_get_route_not_registered_raises(self) -> None:
        """Raise when a command has no registered route."""
        # Create input
        cmd = DummyCmd()

        # Set up mocks: none

        # Execute/Verify
        with pytest.raises(NotImplementedError):
            self.app.get_route(cmd)


@pytest.mark.scenario_ids("TC-SEC-28-06")
class TestHeadersAndApplyHandler(BaseClientTestCase):
    """Test default headers and remote handler error translation."""

    def test_get_headers_returns_defaults(self) -> None:
        """Return the configured default request headers."""
        # Create input
        cmd = DummyCmd()

        # Set up mocks: none

        # Execute
        headers = self.app.get_headers(cmd)

        # Verify
        assert headers == {"Content-Type": "application/json", "X-Test": "1"}

    def test_apply_handler_no_route_raises(self) -> None:
        """Require a registered route before invoking a remote handler."""
        # Create input
        cmd = DummyCmd()

        # Set up mocks: none

        # Execute/Verify
        with pytest.raises(NotImplementedError):
            self.app.apply_handler(cmd, lambda c: None)

    def test_apply_handler_success(self) -> None:
        """Return the result from a successful remote handler."""
        # Create input
        cmd = DummyCmd()
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks
        handler: Callable[[Command], Any] = lambda c: "ok"

        # Execute
        retval = self.app.apply_handler(cmd, handler)

        # Verify
        assert retval == "ok"

    def test_apply_handler_wraps_request_error(self) -> None:
        """Translate request errors into service exceptions."""
        # Create input
        cmd = DummyCmd()
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks
        def _raise(_: Command) -> None:
            raise httpx.RequestError("boom", request=Mock())

        # Execute/Verify
        with pytest.raises(ServiceException) as e:
            self.app.apply_handler(cmd, _raise)
        assert "HTTP request error when handling remote command DummyCmd" in str(
            e.value
        )

    @pytest.mark.parametrize("status", [409, 418])
    def test_apply_handler_wraps_http_status_error_with_status(
        self, status: int
    ) -> None:
        """Preserve HTTP status details when translating response errors."""
        # Create input
        cmd = DummyCmd()
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks
        def _raise(_: Command) -> None:
            raise httpx.HTTPStatusError(
                "boom", request=Mock(), response=Mock(status_code=status)
            )

        # Execute/Verify
        with pytest.raises(RemoteServiceError) as e:
            self.app.apply_handler(cmd, _raise)
        assert (
            f"HTTP status {status} error when handling remote command DummyCmd"
            in str(e.value)
        )
        assert e.value.get_http_status_code() == status

    def test_apply_handler_wraps_http_status_error_without_response(self) -> None:
        """Translate status errors even when the response object is missing."""
        # Create input
        cmd = DummyCmd()
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks
        def _raise(_: Command) -> None:
            err = httpx.HTTPStatusError(
                "boom", request=Mock(), response=Mock(status_code=500)
            )
            err.response = None  # type: ignore[assignment]
            raise err

        # Execute/Verify
        with pytest.raises(RemoteServiceError) as e:
            self.app.apply_handler(cmd, _raise)
        assert "HTTP status unknown error when handling remote command DummyCmd" in str(
            e.value
        )
        assert e.value.get_http_status_code() == 500

    def test_apply_handler_wraps_generic_exception(self) -> None:
        """Translate unexpected handler exceptions into service exceptions."""
        # Create input
        cmd = DummyCmd()
        self.register_route_for(DummyCmd, "endpoint")

        # Set up mocks
        def _raise(_: Command) -> None:
            raise RuntimeError("oops")

        # Execute/Verify
        with pytest.raises(ServiceException) as e:
            self.app.apply_handler(cmd, _raise)
        assert "Error when handling remote command DummyCmd" in str(e.value)


class TestRequestAndStream(BaseClientTestCase):
    """Test request serialization, response handling, and streaming."""

    def test_request_serializes_models_and_handles_empty_responses(
        self,
    ) -> None:
        """Serialize model fields and represent empty responses as None."""
        cmd = DummyCmd()
        self.register_route_for(DummyCmd)
        requests: list[httpx.Request] = []
        model_id = uuid4()

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if request.url.path.endswith("/empty"):
                return httpx.Response(204, request=request)
            return httpx.Response(200, json={"accepted": True}, request=request)

        transport = httpx.MockTransport(respond)

        def make_client(
            _command: Command, _timeout: float | None = None
        ) -> httpx.Client:
            return httpx.Client(transport=transport)

        with patch.object(self.app, "get_client", side_effect=make_client):
            result = self.app.request(
                cmd,
                HttpMethod.POST,
                model=DummyModel(id=model_id, name="ignored"),
                exclude={"name"},
            )
            empty = self.app.request(
                cmd, HttpMethod.GET, route="http://example.org/empty"
            )

        assert result == {"accepted": True}
        assert empty is None
        assert requests[0].url.path == "/endpoint"
        assert json_module.loads(requests[0].content) == {"id": str(model_id)}
        assert requests[0].headers["X-Test"] == "1"
        assert requests[1].url.path == "/empty"

    def test_set_timeout_validates_and_overrides_the_default(self) -> None:
        """Validate per-command timeouts and override the default."""
        assert self.app.get_timeout(DummyCmd) == self.app.DEFAULT_REQUEST_TIMEOUT
        self.app.set_timeout(DummyCmd, 2.5)
        assert self.app.get_timeout(DummyCmd) == 2.5

        for timeout in (0, -1):
            with pytest.raises(ServiceException, match="Timeout must be a positive"):
                self.app.set_timeout(DummyCmd, timeout)

    def test_request_rejects_two_body_sources(self) -> None:
        """Reject requests that provide both model and JSON bodies."""
        command = DummyCmd()
        body = DummyModel(name="model")
        with pytest.raises(ValueError, match="both a Pydantic model and a JSON body"):
            self.app.request(
                command,
                HttpMethod.POST,
                model=body,
                json_body={"name": "json"},
            )

    def test_stream_sends_form_data_without_default_headers(self) -> None:
        """Send form data without applying JSON-oriented default headers."""
        cmd = DummyCmd()
        self.register_route_for(DummyCmd)
        requests: list[httpx.Request] = []

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, content=b"hello world", request=request)

        transport = httpx.MockTransport(respond)

        def make_client(
            _command: Command, _timeout: float | None = None
        ) -> httpx.Client:
            return httpx.Client(transport=transport)

        with patch.object(self.app, "get_client", side_effect=make_client):
            chunks = list(
                self.app.stream(
                    cmd,
                    HttpMethod.POST,
                    form_data={"code": "abc"},
                    params={"page": 1},
                )
            )

        assert "".join(chunks) == "hello world"
        assert requests[0].content == b"code=abc"
        assert "X-Test" not in requests[0].headers

    def test_stream_uses_default_headers_without_form_data(self) -> None:
        """Apply default headers when streaming a model body."""
        cmd = DummyCmd()
        self.register_route_for(DummyCmd)
        requests: list[httpx.Request] = []

        def respond(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            return httpx.Response(200, content=b"stream", request=request)

        transport = httpx.MockTransport(respond)

        def make_client(
            _command: Command, _timeout: float | None = None
        ) -> httpx.Client:
            return httpx.Client(transport=transport)

        with patch.object(self.app, "get_client", side_effect=make_client):
            chunks = list(
                self.app.stream(
                    cmd, HttpMethod.POST, model=DummyModel(name="stream-body")
                )
            )

        assert "".join(chunks) == "stream"
        assert requests[0].headers["X-Test"] == "1"
        assert json_module.loads(requests[0].content) == {
            "id": None,
            "name": "stream-body",
        }

    def test_stream_rejects_two_body_sources(self) -> None:
        """Reject streams that provide both model and JSON bodies."""
        command = DummyCmd()
        body = DummyModel(name="model")
        stream = self.app.stream(
            command,
            HttpMethod.POST,
            model=body,
            json_body={"name": "json"},
        )
        with pytest.raises(ValueError, match="both a Pydantic model and a JSON body"):
            list(stream)


@pytest.mark.scenario_ids("TC-SEC-28-06")
class TestGeneratedCrudRoutes(BaseClientTestCase):
    """Test client-generated CRUD route handling."""

    def test_register_generated_crud_route_builds_path(self) -> None:
        """Build a route from the model entity's plural name."""
        # Create input
        # Set up mocks: none

        # Execute
        route = self.app.register_generated_crud_route(DummyCrud)

        # Verify
        assert route == "http://example.org:8000/dummy_models"

    def test_create_generated_crud_handler_read_all_operations(self) -> None:
        """Map READ_ALL requests to collection and query routes."""
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            set_fake_response(payload=[], status_code=200)
            cmd = DummyCrud(operation=CrudOperation.READ_ALL)
            retval = handler(cmd)
            assert isinstance(retval, list)
            assert FakeClient.last_request == {
                "method": "GET",
                "url": base_route,
                "headers": self.app.get_headers(cmd),
                "params": None,
            }
            assert FakeClient.last_verify == self.app.ssl_context

            query_filter = DummyQueryFilter(q="x")
            payload = [{"id": str(uuid4()), "name": "a"}]
            set_fake_response(payload=payload, status_code=200)
            cmd = DummyCrud(
                operation=CrudOperation.READ_ALL,
                query_filter=query_filter,
                return_id=False,
            )
            retval = handler(cmd)
            assert retval == [DummyModel(**payload[0])]  # type: ignore[arg-type]
            assert FakeClient.last_request["method"] == "POST"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith("/query")  # type: ignore[index]
            assert FakeClient.last_request["headers"] == self.app.get_headers(cmd)

            expected_ids = [uuid4()]
            set_fake_response(payload=[str(expected_ids[0])], status_code=200)
            cmd = DummyCrud(
                operation=CrudOperation.READ_ALL,
                query_filter=query_filter,
                return_id=True,
            )
            retval = handler(cmd)
            assert retval == expected_ids
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                "/query/ids"
            )

    def test_create_generated_crud_handler_read_some_and_one_operations(self) -> None:
        """Map READ_SOME and READ_ONE requests to identifier routes."""
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            ids = [uuid4(), uuid4()]
            payload = [
                {"id": str(ids[0]), "name": "x"},
                {"id": str(ids[1]), "name": "y"},
            ]
            set_fake_response(payload=payload, status_code=200)
            cmd = DummyCrud(operation=CrudOperation.READ_SOME, obj_ids=ids)
            retval = handler(cmd)
            assert retval == [DummyModel(**payload[0]), DummyModel(**payload[1])]
            assert FakeClient.last_request["method"] == "GET"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith("/batch")  # type: ignore[index]
            assert "ids" in FakeClient.last_request["params"]  # type: ignore[index]
            assert json_module.loads(FakeClient.last_request["params"]["ids"]) == [
                str(item_id) for item_id in ids
            ]  # type: ignore[index]

            one_id = uuid4()
            payload = {"id": str(one_id), "name": "z"}  # type: ignore[assignment]
            set_fake_response(payload=payload, status_code=200)
            cmd = DummyCrud(operation=CrudOperation.READ_ONE, obj_ids=one_id)
            retval = handler(cmd)
            assert DummyModel(**payload) == retval  # type: ignore[arg-type]
            assert FakeClient.last_request["method"] == "GET"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                f"/{one_id}"
            )

    def test_create_generated_crud_handler_create_and_update_operations(self) -> None:
        """Map CREATE and UPDATE requests to collection and batch routes."""
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            new_obj = DummyModel(id=uuid4(), name="n1")
            set_fake_response(
                payload=json_module.loads(new_obj.model_dump_json()), status_code=201
            )
            cmd = DummyCrud(operation=CrudOperation.CREATE_ONE, objs=new_obj)
            retval = handler(cmd)
            assert new_obj == retval
            assert FakeClient.last_request["method"] == "POST"  # type: ignore[index]
            assert FakeClient.last_request["url"] == base_route  # type: ignore[index]
            assert FakeClient.last_request["json"] == json_module.loads(
                new_obj.model_dump_json()
            )

            new_objs = [
                DummyModel(id=uuid4(), name="n2"),
                DummyModel(id=uuid4(), name="n3"),
            ]
            set_fake_response(
                payload=[
                    json_module.loads(item.model_dump_json()) for item in new_objs
                ],
                status_code=201,
            )
            cmd = DummyCrud(operation=CrudOperation.CREATE_SOME, objs=new_objs)
            retval = handler(cmd)
            assert new_objs == retval
            assert FakeClient.last_request["method"] == "POST"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                "/batch"
            )

            updated_obj = DummyModel(id=uuid4(), name="u1")
            set_fake_response(
                payload=json_module.loads(updated_obj.model_dump_json()),
                status_code=200,
            )
            cmd = DummyCrud(operation=CrudOperation.UPDATE_ONE, objs=updated_obj)
            retval = handler(cmd)
            assert updated_obj == retval
            assert FakeClient.last_request["method"] == "PUT"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                f"/{updated_obj.id}"
            )

            updated_objs = [
                DummyModel(id=uuid4(), name="u2"),
                DummyModel(id=uuid4(), name="u3"),
            ]
            set_fake_response(
                payload=[
                    json_module.loads(item.model_dump_json()) for item in updated_objs
                ],
                status_code=200,
            )
            cmd = DummyCrud(operation=CrudOperation.UPDATE_SOME, objs=updated_objs)
            retval = handler(cmd)
            assert updated_objs == retval
            assert FakeClient.last_request["method"] == "PUT"  # type: ignore[index]
            assert FakeClient.last_request["url"] == f"{base_route}/batch"  # type: ignore[index]

    def test_create_generated_crud_handler_delete_operations(self) -> None:
        """Map DELETE requests to item and batch routes."""
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            deleted_id = uuid4()
            set_fake_response(payload=str(deleted_id), status_code=200)
            cmd = DummyCrud(operation=CrudOperation.DELETE_ONE, obj_ids=deleted_id)
            retval = handler(cmd)
            assert deleted_id == retval
            assert FakeClient.last_request["method"] == "DELETE"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                f"/{deleted_id}"
            )

            deleted_ids = [uuid4(), uuid4()]
            set_fake_response(
                payload=[str(item_id) for item_id in deleted_ids], status_code=200
            )
            cmd = DummyCrud(operation=CrudOperation.DELETE_SOME, obj_ids=deleted_ids)
            retval = handler(cmd)
            assert deleted_ids == retval
            assert FakeClient.last_request["method"] == "DELETE"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith(  # type: ignore[index]
                "/batch"
            )
            assert "ids" in FakeClient.last_request["params"]  # type: ignore[index]
            assert json_module.loads(FakeClient.last_request["params"]["ids"]) == [
                str(item_id) for item_id in deleted_ids
            ]  # type: ignore[index]

    def test_create_generated_crud_handler_returns_none_for_no_content(self) -> None:
        """Return no object when a generated request receives HTTP 204."""
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            set_fake_response(payload={"ignored": True}, status_code=204)
            cmd = DummyCrud(operation=CrudOperation.READ_ONE, obj_ids=uuid4())

            assert handler(cmd) is None

    def test_create_generated_crud_handler_exists_operations(self) -> None:
        """Handle single and batch existence checks."""
        # Create input
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)
        obj_ids = [uuid4(), uuid4(), uuid4()]

        # Set up mocks
        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            # EXISTS_SOME
            set_fake_response(payload=[True, False, True], status_code=200)
            cmd = DummyCrud(operation=CrudOperation.EXISTS_SOME, obj_ids=obj_ids)
            retval = handler(cmd)

            # Verify
            assert retval == [True, False, True]
            assert FakeClient.last_request["method"] == "GET"  # type: ignore[index]
            assert FakeClient.last_request["url"].endswith("/exists")  # type: ignore[index]
            assert json_module.loads(FakeClient.last_request["params"]["ids"]) == [
                str(obj_id) for obj_id in obj_ids
            ]

            # EXISTS_ONE
            set_fake_response(payload=True, status_code=200)
            cmd = DummyCrud(operation=CrudOperation.EXISTS_ONE, obj_ids=obj_ids[1])
            retval = handler(cmd)
            assert retval

    def test_exists_some_sends_mixed_id_types_to_exists_route(self) -> None:
        """Serialize UUID and legacy string IDs for batch existence checks."""
        # Create input
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(DummyCrud, base_route)
        uuid_id = uuid4()
        legacy_id = "legacy-id"
        cmd = DummyCrud.model_construct(
            operation=CrudOperation.EXISTS_SOME,
            obj_ids=[uuid_id, legacy_id],
            objs=None,
            query_filter=None,
            props={},
        )

        # Set up mocks
        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            set_fake_response(payload=[True, False], status_code=200)
            retval = handler(cmd)

        # Verify
        assert retval == [True, False]
        assert FakeClient.last_request["method"] == "GET"  # type: ignore[index]
        assert FakeClient.last_request["url"].endswith("/exists")  # type: ignore[index]
        assert json_module.loads(FakeClient.last_request["params"]["ids"]) == [
            str(uuid_id),
            legacy_id,
        ]

    def test_generated_handler_unsupported_return_type_raises(self) -> None:
        """Reject generated handlers for unsupported return types."""
        # Create input
        base_route = "http://example.org:8000/dummy_models"
        handler = self.app.create_generated_crud_route_handler(
            UnsupportedCrud, base_route
        )

        # Set up mocks
        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            set_fake_response(payload={"something": "x"}, status_code=200)
            cmd = UnsupportedCrud(operation=CrudOperation.READ_ONE, obj_ids=uuid4())

            # Execute/Verify
            with pytest.raises(NotImplementedError):
                handler(cmd)

    def test_generated_handler_rejects_unknown_operation(self) -> None:
        """Reject CRUD operations without a generated route mapping."""
        handler = self.app.create_generated_crud_route_handler(
            DummyCrud, "http://example.org:8000/dummy_models"
        )
        cmd = DummyCrud.model_construct(
            operation="unsupported",
            objs=None,
            obj_ids=None,
            query_filter=None,
            props={},
            return_id=False,
        )

        with patch("gen_epix.fastapp.client.httpx.Client", FakeClient):
            with pytest.raises(AssertionError, match="Unsupported operation"):
                handler(cmd)


@pytest.mark.scenario_ids("TC-SEC-28-06")
class TestAutoRegistration(BaseClientTestCase):
    """Test automatic registration for domain CRUD commands."""

    def test_init_auto_registers_handlers_for_domain_crud_commands(self) -> None:
        """Register generated routes and handlers during client initialization."""
        # Create input
        domain: Domain = cast(Domain, Mock(spec=Domain))
        domain.crud_commands = [DummyCrud]  # type: ignore[misc,assignment]

        # Set up mocks
        with (
            patch.object(
                Client, "register_generated_crud_route", return_value="/dummy_models"
            ) as reg_route,
            patch.object(Client, "register_handler", return_value=None) as reg_handler,
        ):
            app = Client(
                domain=domain,
                host="example.org",
                port=8000,
                protocol=HttpProtocol.HTTP,
                add_generated_crud_route_handlers=True,
            )

        # Execute: none

        # Verify
        reg_route.assert_called_once_with(DummyCrud)
        assert reg_handler.call_count == 1
        args = reg_handler.call_args.args
        assert args[0] is DummyCrud
        assert callable(args[1])
        # Also verify host_url constructed
        assert app.host_url == "http://example.org:8000"


class RetryCommand(Command):
    """Command used to exercise the client's retry behavior."""

    NAME = "RetryCommand"


RETRY_POLICY = RetryPolicy(
    retryable_status_codes=frozenset({404, 429, 500, 502, 503, 504}),
    wait_schedule=(1, 2, 3),
)


def _status_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "http://example.org/x")
    response = httpx.Response(status, request=request)
    return httpx.HTTPStatusError("boom", request=request, response=response)


def _make_retry_client(
    handler: Callable[[Command], Any], retry_policy: RetryPolicy | None
) -> Client:
    client = Client(
        Domain("retry-test"),
        "example.org",
        8000,
        protocol=HttpProtocol.HTTP,
        retry_policy=retry_policy,
        add_generated_crud_route_handlers=False,
    )
    client.register_route(RetryCommand, "/retry")
    client.register_handler(RetryCommand, handler)
    return client


class Flaky:  # pylint: disable=too-few-public-methods
    """Handler raising configured errors in order before succeeding."""

    def __init__(self, *errors: BaseException) -> None:
        self.errors = list(errors)
        self.calls = 0

    def __call__(self, cmd: Command) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


@pytest.fixture(name="retry_sleeps")
def record_retry_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record retry delays without sleeping."""
    recorded: list[float] = []
    monkeypatch.setattr("tenacity.nap.time.sleep", recorded.append)
    return recorded


class TestRetryPolicy:
    """Test status classification and retry eligibility."""

    @pytest.mark.parametrize("status", [401, 403])
    def test_rejects_auth_status_codes(self, status: int) -> None:
        """Disallow authentication statuses in the retry set."""
        retryable_status_codes = frozenset({500, status})
        with pytest.raises(ValueError):
            RetryPolicy(retryable_status_codes, (1,))

    def test_classifies_network_and_listed_status(self) -> None:
        """Retry network failures and configured HTTP statuses only."""
        assert RETRY_POLICY.is_retryable(httpx.ConnectError("x"))
        assert RETRY_POLICY.is_retryable(httpx.ReadTimeout("x"))
        assert RETRY_POLICY.is_retryable(_status_error(503))
        assert not RETRY_POLICY.is_retryable(ValueError("x"))

    def test_status_from_message_and_cause(self) -> None:
        """Find an HTTP status in exception messages and causes."""
        error = ServiceException("11111111", "HTTP status 502 error")
        assert RetryPolicy.get_remote_http_status(error) == 502

        error = ServiceException("11111111", "no status here")
        error.__cause__ = _status_error(503)
        assert RetryPolicy.get_remote_http_status(error) == 503

    def test_status_from_remote_service_error(self) -> None:
        """Read the status from structured remote-service details."""
        error = RemoteServiceError("11111111", "no status here", {"status_code": 409})
        assert RetryPolicy.get_remote_http_status(error) == 409

    def test_status_fallback_and_non_http(self) -> None:
        """Use documented fallbacks for statusless and non-HTTP failures."""
        assert (
            RetryPolicy.get_remote_http_status(ServiceException("11111111", "x")) == 500
        )
        assert RetryPolicy.get_remote_http_status(_status_error(404)) == 404
        assert RetryPolicy.get_remote_http_status(ValueError("x")) is None

        cause = _status_error(503)
        cause.response = None  # type: ignore[assignment]
        wrapped = ServiceException("11111111", "no status")
        wrapped.__cause__ = cause
        assert RetryPolicy.get_remote_http_status(wrapped) == 500

    def test_network_error_traverses_nested_causes(self) -> None:
        """Find retryable network errors within nested causes."""
        inner = ServiceException("11111111", "inner")
        inner.__cause__ = httpx.ConnectError("network")
        outer = ServiceException("11111111", "outer")
        outer.__cause__ = inner

        assert RetryPolicy(frozenset(), (1,)).is_retryable(outer)

    def test_auth_failures_are_never_retryable(self) -> None:
        """Never retry authentication failures."""
        error = ServiceException("11111111", "HTTP status 401 error")
        assert not RetryPolicy.is_retryable_status(error, frozenset({401, 500}))
        assert not RetryPolicy.is_retryable_status(
            AuthException("11111111", "x"), {500}
        )


class TestClientRetry:
    """Test client retry configuration, delays, and exhaustion behavior."""

    def test_retry_policy_property_returns_configured_policy(self) -> None:
        """Expose the retry policy supplied during client construction."""
        client = _make_retry_client(lambda cmd: "ok", RETRY_POLICY)

        assert client.retry_policy is RETRY_POLICY

    def test_no_policy_means_no_retry(self, retry_sleeps: list[float]) -> None:
        """Avoid retries and delays when no policy is configured."""
        handler = Flaky(_status_error(503), _status_error(503))
        client = _make_retry_client(handler, None)
        command = RetryCommand()

        with pytest.raises(ServiceException):
            client.handle(command)

        assert handler.calls == 1
        assert retry_sleeps == []

    def test_retries_listed_status_then_succeeds(
        self, retry_sleeps: list[float]
    ) -> None:
        """Retry configured statuses and return when a later attempt succeeds."""
        handler = Flaky(_status_error(503), _status_error(404))
        client = _make_retry_client(handler, RETRY_POLICY)

        assert client.handle(RetryCommand()) == "ok"

        assert handler.calls == 3
        assert retry_sleeps == [1, 2]

    def test_exhausted_attempts_reraise_last_error(
        self, retry_sleeps: list[float]
    ) -> None:
        """Reraise the final failure after exhausting scheduled attempts."""
        handler = Flaky(*[_status_error(502) for _ in range(10)])
        client = _make_retry_client(handler, RETRY_POLICY)
        command = RetryCommand()

        with pytest.raises(ServiceException, match="HTTP status 502"):
            client.handle(command)

        assert handler.calls == len(RETRY_POLICY.wait_schedule) + 1
        assert retry_sleeps == [1, 2, 3]

    def test_unlisted_status_is_not_retried(self, retry_sleeps: list[float]) -> None:
        """Propagate HTTP statuses that are absent from the retry policy."""
        handler = Flaky(_status_error(400))
        client = _make_retry_client(handler, RETRY_POLICY)
        command = RetryCommand()

        with pytest.raises(ServiceException):
            client.handle(command)

        assert handler.calls == 1
        assert retry_sleeps == []

    def test_network_errors_are_retried(self, retry_sleeps: list[float]) -> None:
        """Retry connection and read timeout errors."""
        handler = Flaky(httpx.ReadTimeout("t"), httpx.ConnectError("c"))
        client = _make_retry_client(handler, RetryPolicy(frozenset(), (5, 5)))

        assert client.handle(RetryCommand()) == "ok"

        assert handler.calls == 3
        assert retry_sleeps == [5, 5]

    @pytest.mark.parametrize("status", [401, 403])
    def test_auth_status_is_not_retried(
        self, status: int, retry_sleeps: list[float]
    ) -> None:
        """Do not retry authentication statuses even when configured."""
        handler = Flaky(_status_error(status))
        client = _make_retry_client(handler, RETRY_POLICY)
        command = RetryCommand()

        with pytest.raises(ServiceException):
            client.handle(command)

        assert handler.calls == 1
        assert retry_sleeps == []


def _raise_read_timeout() -> None:
    """Raise a timeout with a cause of its own, like httpx does from httpcore."""
    try:
        raise OSError("socket detail")
    except OSError as e:
        raise httpx.ReadTimeout("timed out") from e


class TestStackTraceExemption:
    """A registered exception type suppresses the logged stack trace; nothing else changes."""

    @staticmethod
    def _failed_client_command(
        caplog: pytest.LogCaptureFixture,
        error: BaseException,
        *exempt: type[Exception],
    ) -> tuple[logging.LogRecord, ServiceException]:
        client = Client(
            Domain("trace-test"),
            "example.org",
            8000,
            protocol=HttpProtocol.HTTP,
            add_generated_crud_route_handlers=False,
            logger=logging.getLogger("trace-test"),
        )
        client.register_route(RetryCommand, "/retry")
        client.register_handler(RetryCommand, Flaky(error))
        for exempt_class in exempt:
            client.register_stack_trace_exemption(exempt_class)
        command = RetryCommand()
        with caplog.at_level(logging.ERROR, logger="trace-test"):
            with pytest.raises(ServiceException) as raised:
                client.handle(command)
        return TestStackTraceExemption._the_error_record(caplog), raised.value

    @staticmethod
    def _failed_app_command(
        caplog: pytest.LogCaptureFixture,
        error: BaseException,
        *exempt: type[Exception],
    ) -> tuple[logging.LogRecord, BaseException]:
        """Fail a command on an `App` directly: the error is not a ServiceException."""
        app = App(logger=logging.getLogger("trace-test"))
        app.register_handler(RetryCommand, Flaky(error))
        for exempt_class in exempt:
            app.register_stack_trace_exemption(exempt_class)
        command = RetryCommand()
        with caplog.at_level(logging.ERROR, logger="trace-test"):
            with pytest.raises(Exception) as raised:
                app.handle(command)
        return TestStackTraceExemption._the_error_record(caplog), raised.value

    @staticmethod
    def _the_error_record(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
        records = [r for r in caplog.records if r.levelno == logging.ERROR]
        assert len(records) == 1
        return records[0]

    @staticmethod
    def _wrapped_timeout() -> RuntimeError:
        try:
            try:
                _raise_read_timeout()
            except httpx.ReadTimeout as timeout:
                raise RuntimeError("wrapper") from timeout
        except RuntimeError as wrapper:
            return wrapper
        raise AssertionError("unreachable")

    def test_nothing_is_registered_by_default(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Include a traceback when no exception exemption is registered."""
        record, raised = self._failed_client_command(caplog, httpx.ReadTimeout("t"))

        assert record.exc_info is not None
        assert record.exc_info[1] is raised
        assert "ReadTimeout" in "".join(traceback.format_exception(*record.exc_info))

    def test_a_registered_cause_suppresses_the_trace(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Suppress the traceback when a registered cause is present."""
        record, _ = self._failed_client_command(
            caplog, httpx.ReadTimeout("t"), httpx.HTTPError
        )

        assert not record.exc_info
        assert "HTTP request error" in record.getMessage()  # the message still says why

    def test_a_registered_base_class_matches_subclasses(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Match registered exception base classes against subclasses."""
        record, _ = self._failed_client_command(
            caplog, _status_error(500), httpx.HTTPError
        )

        assert not record.exc_info

    @pytest.mark.parametrize("error", [ValueError("bad response"), KeyError("id")])
    def test_other_errors_keep_the_full_trace(
        self, error: BaseException, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Keep full tracebacks for errors outside the exemption hierarchy."""
        record, _ = self._failed_client_command(caplog, error, httpx.HTTPError)

        assert record.exc_info is not None
        assert record.exc_info[1] is not None
        assert record.exc_info[1].__cause__ is error

    def test_a_registered_top_level_type_suppresses_the_trace(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Suppress traces when the top-level exception type is registered."""
        record, _ = self._failed_client_command(
            caplog, ValueError("v"), ServiceException
        )

        assert not record.exc_info

    def test_the_raised_exception_is_not_changed(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Preserve exception identity, cause, and traceback during translation."""
        error: httpx.ReadTimeout | None = None
        try:
            _raise_read_timeout()
        except httpx.ReadTimeout as caught:
            error = caught
        assert error is not None
        _, raised = self._failed_client_command(caplog, error, httpx.HTTPError)

        assert raised.__cause__ is error
        assert isinstance(error.__cause__, OSError)
        assert error.__traceback__ is not None
        assert raised.__traceback__ is not None

    def test_a_cause_cycle_ends(self) -> None:
        """Terminate exception-chain checks when causes form a cycle."""
        app = App(logger=logging.getLogger("trace-test"))
        app.register_stack_trace_exemption(OSError)
        first, second = RuntimeError("first"), RuntimeError("second")
        first.__cause__, second.__cause__ = second, first

        assert not app._is_exempted_from_stack_trace(first)  # pylint: disable=protected-access

    def test_an_unexpected_error_with_a_registered_cause_has_no_trace(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Suppress unexpected app-command traces for registered causes."""
        record, _ = self._failed_app_command(
            caplog, self._wrapped_timeout(), httpx.HTTPError
        )

        assert not record.exc_info
        assert record.stack_info is None

    def test_an_unexpected_error_keeps_trace_and_stack_info_by_default(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Keep trace and stack information for unexpected failures by default."""
        record, raised = self._failed_app_command(caplog, self._wrapped_timeout())

        assert record.exc_info is not None
        assert record.exc_info[1] is raised
        assert record.stack_info is not None

    def test_an_unexpected_unregistered_error_keeps_trace_and_stack_info(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Keep trace details when an unexpected error has no registered cause."""
        record, raised = self._failed_app_command(
            caplog, ValueError("bad"), httpx.HTTPError
        )

        assert record.exc_info is not None
        assert record.exc_info[1] is raised
        assert record.stack_info is not None

    def test_an_unexpected_error_is_raised_unchanged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Preserve an unexpected exception raised from an app command."""
        error = self._wrapped_timeout()
        _, raised = self._failed_app_command(caplog, error, httpx.HTTPError)

        assert raised is error
        assert isinstance(error.__cause__, httpx.ReadTimeout)
        assert error.__traceback__ is not None
