"""Dictionary repository unit-of-work implementation."""

from typing import ClassVar

from gen_epix.fastapp.unit_of_work import BaseUnitOfWork


class DictUnitOfWork(BaseUnitOfWork):
    """Encapsulates a unit of work for the in-memory dictionary repository."""

    # Writes are applied to the dictionaries immediately and cannot be undone
    UNDOES_WRITES_ON_ROLLBACK: ClassVar[bool] = False

    def commit(self) -> None:
        """Keep changes already applied to the dictionary repository."""
        return None

    def rollback(self) -> None:
        """Leave immediately applied dictionary changes unchanged."""
        return None
