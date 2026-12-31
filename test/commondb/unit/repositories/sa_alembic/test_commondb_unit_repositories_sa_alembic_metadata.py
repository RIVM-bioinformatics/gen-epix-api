"""Tests for CommonDB unit repositories sa_alembic
test_commondb_unit_repositories_sa_alembic_metadata."""

from types import SimpleNamespace

import sqlalchemy as sa

import gen_epix.commondb.repositories.sa_alembic.metadata as metadata_module


def test_get_target_metadata_deduplicates_shared_metadata(monkeypatch):
    """Verify expected behavior for get target metadata deduplicates shared metadata."""
    shared_metadata = sa.MetaData()
    other_metadata = sa.MetaData()

    class FirstModel:
        """Support tests involving first model."""

        metadata = shared_metadata

    class AnotherSharedModel:
        """Support tests involving another shared model."""

        metadata = shared_metadata

    class OtherModel:
        """Support tests involving other model."""

        metadata = other_metadata

    class ModelWithoutMetadata:
        """Support tests involving model without metadata."""

        metadata = None

    class ModelWithInvalidMetadata:
        """Support tests involving model with invalid metadata."""

        metadata = object()

    monkeypatch.setattr(
        metadata_module,
        "sa_model",
        SimpleNamespace(
            alias=FirstModel,
            first=FirstModel,
            another_shared=AnotherSharedModel,
            other=OtherModel,
            without_metadata=ModelWithoutMetadata,
            invalid_metadata=ModelWithInvalidMetadata,
            non_model=object(),
        ),
    )

    result = metadata_module._get_target_metadata()

    assert len(result) == 2
    assert result[0] is shared_metadata
    assert result[1] is other_metadata


def test_get_target_metadata_returns_empty_tuple_without_metadata_classes(monkeypatch):
    """Verify expected behavior for get target metadata returns empty tuple without
    metadata classes."""

    class ModelWithoutMetadata:
        """Support tests involving model without metadata."""

        metadata = None

    monkeypatch.setattr(
        metadata_module,
        "sa_model",
        SimpleNamespace(
            without_metadata=ModelWithoutMetadata,
            non_model=object(),
        ),
    )

    assert not metadata_module._get_target_metadata()
