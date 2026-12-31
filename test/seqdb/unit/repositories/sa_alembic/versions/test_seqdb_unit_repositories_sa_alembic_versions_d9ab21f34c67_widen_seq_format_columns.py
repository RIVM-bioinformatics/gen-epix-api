"""Test the mapped sequence-format column migration."""

from importlib import import_module
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.dialects import mssql

migration = import_module(
    "gen_epix.seqdb.repositories.sa_alembic.versions."
    "d9ab21f34c67_widen_seq_format_columns"
)


@pytest.mark.parametrize(
    ("direction", "expected_length", "expected_tables"),
    [
        ("upgrade", 25, ["allele", "ref_allele", "ref_seq"]),
        ("downgrade", 16, ["allele", "ref_allele", "ref_seq"]),
    ],
)
def test_migration_alters_all_mapped_sequence_format_columns(
    monkeypatch: pytest.MonkeyPatch,
    direction: str,
    expected_length: int,
    expected_tables: list[str],
) -> None:
    """Compile each mapped enum width as the expected SQL Server VARCHAR."""
    alter_calls: list[tuple[str, str, dict[str, Any]]] = []

    def record_alter_column(table_name: str, column_name: str, **kwargs: Any) -> None:
        alter_calls.append((table_name, column_name, kwargs))

    monkeypatch.setattr(migration.op, "alter_column", record_alter_column)
    getattr(migration, direction)()

    assert [table_name for table_name, _, _ in alter_calls] == expected_tables
    for _, column_name, kwargs in alter_calls:
        assert column_name == "seq_format"
        assert kwargs["schema"] == "seq"
        assert kwargs["existing_nullable"] is True
        column_type = kwargs["type_"]
        assert isinstance(column_type, sa.Enum)
        assert column_type.length == expected_length
        assert column_type.compile(dialect=mssql.dialect()) == (
            f"VARCHAR({expected_length})"
        )
