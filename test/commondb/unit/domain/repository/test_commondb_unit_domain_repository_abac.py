"""Tests for CommonDB unit domain repository
test_commondb_unit_domain_repository_abac."""

from inspect import isabstract

from gen_epix.commondb.domain.repository.abac import BaseAbacRepository
from gen_epix.fastapp import BaseRepository


def test_base_abac_repository_preserves_abstract_repository_contract() -> None:
    """Verify expected behavior for base abac repository preserves abstract
    repository contract."""
    assert issubclass(BaseAbacRepository, BaseRepository)
    assert isabstract(BaseAbacRepository)
