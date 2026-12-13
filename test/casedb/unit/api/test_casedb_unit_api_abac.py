"""Unit tests for the casedb ABAC endpoint registration adapter."""

from uuid import uuid4

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute

from gen_epix.casedb.api import abac as casedb_abac
from gen_epix.casedb.domain import command, enum, model
from gen_epix.commondb.domain.model.organization import User
from test.util.mock_compat import Mock, patch


@pytest.fixture(name="common_factory")
def common_factory_fixture():
    """Patch the shared ABAC endpoint factory."""
    with patch(f"{casedb_abac.__name__}.create_common_abac_endpoints") as factory:
        yield factory


def test_delegates_with_casedb_abac_service_type(common_factory) -> None:
    """Delegate to the shared factory using the casedb ABAC service type."""
    router, app, handler = Mock(), Mock(), Mock()

    casedb_abac.create_abac_endpoints(router, app, handler)

    common_factory.assert_called_once_with(
        router=router,
        app=app,
        service_type=enum.ServiceType.ABAC,
        handle_exception=handler,
    )


def test_handle_exception_defaults_to_none(common_factory) -> None:
    """Pass None through when no exception handler is supplied."""
    casedb_abac.create_abac_endpoints(Mock(), Mock())

    assert common_factory.call_args.kwargs["handle_exception"] is None


def test_extra_kwargs_are_ignored(common_factory) -> None:
    """Swallow unknown keyword arguments instead of forwarding them."""
    casedb_abac.create_abac_endpoints(Mock(), Mock(), unexpected=1)

    assert "unexpected" not in common_factory.call_args.kwargs
    assert set(common_factory.call_args.kwargs) == {
        "router",
        "app",
        "service_type",
        "handle_exception",
    }


def test_factory_exception_propagates(common_factory) -> None:
    """Propagate errors raised by the shared factory."""
    common_factory.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        casedb_abac.create_abac_endpoints(Mock(), Mock())


def test_retrieve_ref_data_access_endpoint_dispatches_command(
    common_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dispatch the authenticated user through the reference-access command."""
    app = Mock()
    app.impl.registered_user_dependency = str
    router = APIRouter()
    user = User(
        id=uuid4(),
        key="test@example.com",
        email="test@example.com",
        roles={"ORG_USER"},
        organization_id=uuid4(),
        is_active=True,
    )
    access = model.RefDataAccess(user_id=None, is_full_access=True)
    handle_exception = Mock()
    handle_command = Mock(return_value=access)
    monkeypatch.setattr(casedb_abac, "handle_command", handle_command)

    casedb_abac.create_abac_endpoints(router, app, handle_exception)

    endpoint = next(
        route.endpoint
        for route in router.routes
        if isinstance(route, APIRoute) and route.path == "/retrieve/ref_data_access"
    )
    assert endpoint(user=user) is access

    input_command = handle_command.call_args.kwargs["input_command"]
    assert isinstance(input_command, command.RetrieveRefDataAccessCommand)
    assert input_command.user is user
    handle_command.assert_called_once()
    assert handle_command.call_args.kwargs["app"] is app
    assert handle_command.call_args.kwargs["user"] is user
    assert handle_command.call_args.kwargs["input_handle_exception"] is handle_exception
    assert handle_command.call_args.kwargs["input_command"] is input_command
