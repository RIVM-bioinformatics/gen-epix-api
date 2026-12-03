"""Add sample.omopdb_specimen_trace and sample.casedb_case_trace.

Revision ID: 3c5f2462e284
Revises: 274cb3c5bedf
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "3c5f2462e284"
down_revision = "274cb3c5bedf"
branch_labels = None
depends_on = None


def _set_empty_where_null(table_name: str, column_name: str, schema: str) -> None:
    """Set a JSON column to an empty dict where it is NULL."""
    table = sa.table(table_name, sa.column(column_name, sa.JSON()), schema=schema)
    # A SQL literal, not a bound {}: offline (--sql) generation renders binds
    # as literals, and SQLAlchemy cannot render a JSON-typed bind that way.
    op.execute(
        sa.update(table)
        .where(table.c[column_name].is_(None))
        .values({column_name: sa.literal_column("'{}'")})
    )


def upgrade() -> None:
    """Add the trace columns to SEQDB samples."""
    op.add_column(
        "sample",
        sa.Column("omopdb_specimen_trace", sa.JSON(), nullable=True),
        schema="seq",
    )
    op.add_column(
        "sample",
        sa.Column("casedb_case_trace", sa.JSON(), nullable=True),
        schema="seq",
    )
    _set_empty_where_null("sample", "omopdb_specimen_trace", "seq")
    _set_empty_where_null("sample", "casedb_case_trace", "seq")


def downgrade() -> None:
    """Drop the trace columns from SEQDB samples."""
    op.drop_column("sample", "casedb_case_trace", schema="seq")
    op.drop_column("sample", "omopdb_specimen_trace", schema="seq")
