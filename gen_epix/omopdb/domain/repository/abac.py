"""Expose the shared attribute-based access repository for OmopDB."""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

from gen_epix.commondb.domain.repository import (
    BaseAbacRepository as BaseAbacRepository,
)

__all__ = ["BaseAbacRepository"]
