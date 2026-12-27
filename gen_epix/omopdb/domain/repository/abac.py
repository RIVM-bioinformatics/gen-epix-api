"""Expose the shared attribute-based access repository for OmopDB."""

from gen_epix.commondb.domain.repository import (
    BaseAbacRepository as BaseAbacRepository,
)

__all__ = ["BaseAbacRepository"]
