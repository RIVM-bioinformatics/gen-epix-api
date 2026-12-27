"""Shared pytest fixtures for CommonDB tests."""

from test.test_client.pytest_hooks import rewrite_parametrized_dependency_markers


def pytest_collection_modifyitems(items):
    """Configure pytest collection for the integration tests."""
    rewrite_parametrized_dependency_markers(items)
