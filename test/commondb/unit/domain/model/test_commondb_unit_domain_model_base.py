"""
Unit tests for ModelNoId.set_modified and ModelNoId.set_created.

Test coverage:
- set_modified: always sets fields, leaves created_at untouched, timestamps are UTC-aware
- set_created: always sets all three fields atomically, timestamps are UTC-aware

"""

from uuid import uuid4

import pytest

from gen_epix.commondb.domain.model.base import ModelNoId


# TODO: check scenario ids, how are they determined?
@pytest.mark.scenario_ids("TC-MODEL-01")
class TestSetModified:
    """Group tests for set modified."""

    def setup_method(self) -> None:
        """Support setup method in the test suite."""
        self.user_id = uuid4()
        self.model = ModelNoId()

    def test_sets_modified_at_and_modified_by_when_unset(self) -> None:
        """Verify expected behavior for sets modified at and modified by when unset."""
        self.model.set_modified(self.user_id)

        assert self.model.modified_at is not None
        assert self.model.modified_by == self.user_id

    def test_does_not_touch_created_at(self) -> None:
        """Verify expected behavior for does not touch created at."""
        self.model.set_modified(self.user_id)

        assert self.model.created_at is None

    def test_modified_at_is_utc_aware(self) -> None:
        """Verify expected behavior for modified at is utc aware."""
        self.model.set_modified(self.user_id)

        assert self.model.modified_at is not None
        assert self.model.modified_at.tzinfo is not None


@pytest.mark.scenario_ids("TC-MODEL-02")
class TestSetCreated:
    """Group tests for set created."""

    def setup_method(self) -> None:
        """Support setup method in the test suite."""
        self.user_id = uuid4()
        self.model = ModelNoId()

    def test_sets_all_three_fields(self) -> None:
        """Verify expected behavior for sets all three fields."""
        self.model.set_created(self.user_id)

        assert self.model.created_at is not None
        assert self.model.modified_at is not None
        assert self.model.modified_by == self.user_id

    def test_created_at_and_modified_at_are_equal(self) -> None:
        """Verify expected behavior for created at and modified at are equal."""
        self.model.set_created(self.user_id)

        assert self.model.created_at == self.model.modified_at

    def test_timestamps_are_utc_aware(self) -> None:
        """Verify expected behavior for timestamps are utc aware."""
        self.model.set_created(self.user_id)

        assert self.model.created_at is not None
        assert self.model.modified_at is not None
        assert self.model.created_at.tzinfo is not None
        assert self.model.modified_at.tzinfo is not None
