"""Tests for isolation of FastApp dispatch state across workers."""

# The concurrency test asserts the private dispatch stack's worker-local behavior.
# pylint: disable=protected-access

from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from gen_epix.fastapp.app import App
from gen_epix.fastapp.model import Command

pytestmark = pytest.mark.integration


def test_dispatch_context_is_private_to_worker() -> None:
    """Test that the dispatch context is private to each worker."""
    app = App(logger=None)
    command = Command()
    with ThreadPoolExecutor(1) as pool:

        def observe(active: Command) -> None:
            assert app._command_stack == [active]
            assert pool.submit(lambda: tuple(app._command_stack)).result(5) == ()

        with patch.object(app, "get_handler", return_value=observe):
            app.handle(command)
    assert app._command_stack == []
