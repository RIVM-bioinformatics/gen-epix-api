"""Test that remote-app errors are returned opaquely by the API exception handler."""

import pytest
from fastapi import HTTPException

from gen_epix.commondb.api.exc import handle_command, handle_exception
from gen_epix.fastapp.exc import RemoteServiceError, ServiceException
from test.util.mock_compat import Mock

_REMOTE_MESSAGE = (
    "HTTP status {status} error when handling remote command X: "
    "Client error for url 'https://seqdb.internal/v1/secret'"
)


def _app() -> Mock:
    app = Mock()
    app.create_log_message.return_value = "log message"
    return app


@pytest.mark.parametrize("status", [401, 403, 404, 409, 422, 429, 500, 502, 504])
def test_remote_service_error_is_returned_as_opaque_500(status: int) -> None:
    """Verify expected behavior for remote service error is returned as opaque 500."""
    error = RemoteServiceError(
        "b7b0a22c", _REMOTE_MESSAGE.format(status=status), {"status_code": status}
    )

    app = _app()
    with pytest.raises(HTTPException) as e:
        handle_exception(app, None, "id", None, error)

    assert e.value.status_code == 500
    assert e.value.detail == "System unavailable"
    assert not e.value.headers


def test_service_exception_caused_by_remote_service_error_is_opaque() -> None:
    """Verify expected behavior for service exception caused by remote service error
    is opaque."""
    remote = RemoteServiceError(
        "b7b0a22c", _REMOTE_MESSAGE.format(status=401), {"status_code": 401}
    )
    wrapper = ServiceException("11111111", "wrapped", remote.http_props)
    wrapper.__cause__ = remote

    app = _app()
    with pytest.raises(HTTPException) as e:
        handle_exception(app, None, "id", None, wrapper)

    assert e.value.status_code == 500
    assert e.value.detail == "System unavailable"


def test_plain_service_exception_keeps_its_own_status() -> None:
    """Verify expected behavior for plain service exception keeps its own status."""
    error = ServiceException("11111111", "x", {"status_code": 409})

    app = _app()
    with pytest.raises(HTTPException) as e:
        handle_exception(app, None, "id", None, error)

    assert e.value.status_code == 409


def test_handle_command_uses_builtin_handler_when_callback_is_omitted() -> None:
    """Verify expected behavior for handle command uses builtin handler when callback
    is omitted."""
    app = _app()
    app.handle.side_effect = ValueError("command failed")

    with pytest.raises(HTTPException) as error:
        handle_command(app, None, "log-id", object(), None)

    assert error.value.status_code == 500
    app.create_log_message.assert_called_once()
