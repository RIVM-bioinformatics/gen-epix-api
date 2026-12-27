"""Shared pytest fixtures for CommonDB tests."""

import datetime

DEFAULT_CREATED_AT = datetime.datetime(2023, 1, 1, tzinfo=datetime.timezone.utc)
DEFAULT_MODIFIED_AT = datetime.datetime(2023, 6, 1, tzinfo=datetime.timezone.utc)
