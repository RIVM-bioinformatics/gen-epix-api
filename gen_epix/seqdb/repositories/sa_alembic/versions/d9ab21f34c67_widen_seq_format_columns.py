"""Widen mapped sequence-format columns for the reference-based codecs.

Revision ID: d9ab21f34c67
Revises: 3c5f2462e284
Create Date: 2026-12-31
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

# Alembic requires these identifiers; its operation methods are generated dynamically.
# pylint: disable=invalid-name,no-member
# revision identifiers, used by Alembic.
revision = "d9ab21f34c67"
down_revision = "3c5f2462e284"
branch_labels = None
depends_on = None

_OLD_SEQ_FORMAT = sa.Enum(
    "HASH_ONLY",
    "STR_DNA",
    "STR_DNA_INCL_GAP",
    "NEXTCLADE",
    name="seqformat",
    length=16,
)
_NEW_SEQ_FORMAT = sa.Enum(
    "HASH_ONLY",
    "STR_DNA",
    "STR_DNA_INCL_GAP",
    "NEXTCLADE",
    "STR_DNA_GZB64",
    "STR_DNA_INCL_GAP_GZB64",
    "DNA_COMPACT_B64",
    "DNA_COMPACT_REF_BASED_B64",
    "JDNA_REF_BASED_B64",
    name="seqformat",
    length=25,
)
_SEQ_FORMAT_TABLES = ("allele", "ref_allele", "ref_seq")


def upgrade() -> None:
    """Widen every mapped sequence-format column for the new enum names."""
    for table_name in _SEQ_FORMAT_TABLES:
        op.alter_column(
            table_name,
            "seq_format",
            existing_type=_OLD_SEQ_FORMAT,
            type_=_NEW_SEQ_FORMAT,
            existing_nullable=True,
            schema="seq",
        )


def downgrade() -> None:
    """Restore the original enum width and labels."""
    for table_name in _SEQ_FORMAT_TABLES:
        op.alter_column(
            table_name,
            "seq_format",
            existing_type=_NEW_SEQ_FORMAT,
            type_=_OLD_SEQ_FORMAT,
            existing_nullable=True,
            schema="seq",
        )
