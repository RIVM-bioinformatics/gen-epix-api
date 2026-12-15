"""Rename case.cohort to omopdb_cohort_trace and add seqdb_sample_trace.

Revision ID: d45f59bb53f0
Revises: 31d021dcf0ae
Create Date: 2026-12-01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision = "d45f59bb53f0"
down_revision = "31d021dcf0ae"
branch_labels = None
depends_on = None


def _copy_column(source: str, target: str) -> None:
    """Copy the non-null values of one JSON column of case.case to another."""
    case_table = sa.table(
        "case",
        sa.column(source, sa.JSON()),
        sa.column(target, sa.JSON()),
        schema="case",
    )
    op.execute(
        sa.update(case_table)
        .where(case_table.c[source].is_not(None))
        .values({target: case_table.c[source]})
    )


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
    """Move case.cohort to omopdb_cohort_trace, keeping its data, and add seqdb_sample_trace."""
    op.add_column(
        "case",
        sa.Column("omopdb_cohort_trace", sa.JSON(), nullable=True),
        schema="case",
    )
    _copy_column("cohort", "omopdb_cohort_trace")
    op.drop_column("case", "cohort", schema="case")
    op.add_column(
        "case",
        sa.Column("seqdb_sample_trace", sa.JSON(), nullable=True),
        schema="case",
    )
    _set_empty_where_null("case", "omopdb_cohort_trace", "case")
    _set_empty_where_null("case", "seqdb_sample_trace", "case")


def downgrade() -> None:
    """Drop seqdb_sample_trace and move omopdb_cohort_trace back to case.cohort."""
    op.drop_column("case", "seqdb_sample_trace", schema="case")
    op.add_column(
        "case",
        sa.Column("cohort", sa.JSON(), nullable=True),
        schema="case",
    )
    _copy_column("omopdb_cohort_trace", "cohort")
    op.drop_column("case", "omopdb_cohort_trace", schema="case")
