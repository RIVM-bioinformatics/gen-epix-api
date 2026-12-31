"""Concurrency tests for token introspection and identity-provider refresh."""

# These tests inspect refresh state to verify atomic publication and ownership.
# pylint: disable=protected-access

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import MagicMock, Mock, patch

import pytest

from gen_epix.fastapp.app import App
from gen_epix.fastapp.services.auth.model import OidcServerCfg
from gen_epix.fastapp.services.auth.oauth_idp_client import OauthIdpClient
from gen_epix.fastapp.services.auth.service import AuthService
from gen_epix.fastapp.services.auth.token_introspection_manager import (
    TokenIntrospectionManager,
)

pytestmark = pytest.mark.integration


def test_concurrent_introspection_shares_lookup() -> None:
    """Test that concurrent introspection requests share the lookup."""
    manager = TokenIntrospectionManager(Mock(spec=OidcServerCfg), "offline", True)
    entered, peer_started, duplicate = Event(), Event(), Event()

    def lookup(_token: str) -> bool:
        if entered.is_set():
            duplicate.set()
        entered.set()
        assert peer_started.wait(5)
        duplicate.wait(0.25)
        return True

    def check_again() -> None:
        """Perform a second introspection check."""
        peer_started.set()
        manager.introspect_token("sample", {"exp": manager._now() + 60})

    with (
        patch.object(
            manager, "_introspect_token_with_server", side_effect=lookup
        ) as fetch,
        ThreadPoolExecutor(2) as pool,
    ):
        first = pool.submit(
            manager.introspect_token, "sample", {"exp": manager._now() + 60}
        )
        assert entered.wait(5)
        second = pool.submit(check_again)
        first.result(5)
        second.result(5)
    fetch.assert_called_once()


def test_signing_keys_publish_complete_snapshot() -> None:
    """Test that signing keys publish a complete snapshot."""
    client = OauthIdpClient.__new__(OauthIdpClient)
    client.server_cfg = Mock(jwks_uri="offline")
    client.ssl_context = True
    client._signing_keys = {"old": Mock()}
    parsed, publish = Event(), Event()

    def parse(_data: dict[str, str]) -> Mock:
        parsed.set()
        assert publish.wait(5)
        return Mock()

    with (
        patch("httpx.Client") as http,
        patch("jwt.PyJWK.from_dict", side_effect=parse),
        ThreadPoolExecutor(1) as pool,
    ):
        response = http.return_value.__enter__.return_value.get.return_value
        response.json.return_value = {
            "keys": [{"kid": "new", "kty": "RSA", "use": "sig"}]
        }
        result = pool.submit(client._load_keys)
        try:
            assert parsed.wait(5)
            assert set(client._signing_keys) == {"old"}
        finally:
            publish.set()
        result.result(5)
    assert set(client._signing_keys) == {"new"}


def test_pending_provider_retry_has_one_owner() -> None:
    """Test that only one thread owns the retry of pending provider initialization."""
    service = AuthService(App(logger=None), register_handlers=False)
    service._pending_idp_client_cfgs = [{"name": "offline"}]
    entered, finish = Event(), Event()

    def initialize(_config: dict) -> MagicMock:
        if not entered.is_set():
            entered.set()
            assert finish.wait(5)
        return MagicMock()

    with (
        patch.object(service, "_init_idp_client", side_effect=initialize) as init,
        ThreadPoolExecutor(2) as pool,
    ):
        first = pool.submit(service._retry_pending_idp_clients)
        try:
            assert entered.wait(5)
            pool.submit(service._retry_pending_idp_clients).result(5)
        finally:
            finish.set()
        first.result(5)
    init.assert_called_once()
    assert len(service.idp_clients) == 1
