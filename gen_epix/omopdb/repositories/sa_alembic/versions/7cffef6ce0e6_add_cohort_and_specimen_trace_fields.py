"""Add cohort.casedb_case_trace and specimen.seqdb_sample_trace.

Revision ID: 7cffef6ce0e6
Revises: 4c60bf3993c5
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "7cffef6ce0e6"
down_revision = "4c60bf3993c5"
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
    """Add the trace columns to OMOP cohorts and specimens."""
    op.add_column(
        "cohort",
        sa.Column("casedb_case_trace", sa.JSON(), nullable=True),
        schema="omop",
    )
    op.add_column(
        "specimen",
        sa.Column("seqdb_sample_trace", sa.JSON(), nullable=True),
        schema="omop",
    )
    _set_empty_where_null("cohort", "casedb_case_trace", "omop")
    _set_empty_where_null("specimen", "seqdb_sample_trace", "omop")


def downgrade() -> None:
    """Drop the trace columns from OMOP cohorts and specimens."""
    op.drop_column("specimen", "seqdb_sample_trace", schema="omop")
    op.drop_column("cohort", "casedb_case_trace", schema="omop")
