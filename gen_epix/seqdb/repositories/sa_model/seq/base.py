"""Define SQLAlchemy persistence mappings for seqdb repositories.sa_model.seq.base."""

from enum import IntEnum
from uuid import UUID

import sqlalchemy as sa
from pydantic import JsonValue
from sqlalchemy.orm import Mapped
from sqlalchemy_utils.types.uuid import UUIDType

from gen_epix.commondb.repositories.sa_model import get_mixin_mapped_column
from gen_epix.commondb.repositories.sa_model.util import create_mapped_column
from gen_epix.seqdb.domain import DOMAIN, enum, model


class ContentMixin[FormatType: IntEnum]:  # pylint: disable=invalid-name
    """Encapsulates a SQLAlchemy model mixin for adding content-related fields."""

    format: Mapped[FormatType] = get_mixin_mapped_column(
        model.ContentMixin, "format", sa.Integer
    )
    content_hash: Mapped[UUID] = get_mixin_mapped_column(
        model.ContentMixin, "content_hash", UUIDType
    )
    content: Mapped[str] = get_mixin_mapped_column(
        model.ContentMixin, "content", sa.Text
    )
    content2: Mapped[str | None] = get_mixin_mapped_column(
        model.ContentMixin, "content2", sa.Text, nullable=True
    )


class QualityMixin:
    """Encapsulates a SQLAlchemy model mixin for adding standard fields."""

    qc_result_machine: Mapped[enum.QualityControlResult] = get_mixin_mapped_column(
        model.QualityMixin, "qc_result_machine", sa.String
    )
    qc_result_human: Mapped[enum.QualityControlResult] = get_mixin_mapped_column(
        model.QualityMixin, "qc_result_human", sa.String
    )
    qc_score: Mapped[float] = get_mixin_mapped_column(
        model.QualityMixin, "qc_score", sa.Float
    )
    qc_report: Mapped[JsonValue | None] = get_mixin_mapped_column(
        model.QualityMixin, "qc_report", sa.JSON, nullable=True
    )


class SeqMixin:
    """Encapsulates a SQLAlchemy model mixin for adding standard fields."""

    seq: Mapped[str] = create_mapped_column(DOMAIN, model.BaseSeq, "seq")
    seq_format: Mapped[enum.SeqFormat] = create_mapped_column(
        DOMAIN, model.BaseSeq, "seq_format"
    )
    length: Mapped[int] = create_mapped_column(DOMAIN, model.BaseSeq, "length")
