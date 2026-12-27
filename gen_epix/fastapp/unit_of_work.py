"""Unit-of-work interface for transactional repository operations."""

import abc
from types import TracebackType
from typing import ClassVar, Self


class BaseUnitOfWork(abc.ABC):
    """Encapsulates the base context manager for repository transaction boundaries."""

    # Whether rollback() undoes the writes made in this unit of work. A repository
    # that applies writes immediately and cannot undo them sets it to False.
    UNDOES_WRITES_ON_ROLLBACK: ClassVar[bool] = True

    def __init__(self) -> None:
        """Initialize a BaseUnitOfWork instance."""
        self._is_managing_context: bool = False

    @property
    def is_managing_context(self) -> bool:
        """Return whether managing context."""
        return self._is_managing_context

    @abc.abstractmethod
    def commit(self) -> None:
        """Commit the transaction managed by this unit of work.

        Subclasses implement persistence-specific commit behavior.

        Raises:
            NotImplementedError: Always, until a concrete unit of work implements it.
        """
        raise NotImplementedError()

    @abc.abstractmethod
    def rollback(self) -> None:
        """Roll back the transaction managed by this unit of work.

        Subclasses implement persistence-specific rollback behavior.

        Raises:
            NotImplementedError: Always, until a concrete unit of work implements it.
        """
        raise NotImplementedError()

    def flush(self) -> None:
        """Flush the requested value."""
        return None

    def __enter__(self) -> Self:
        """Enter the managed context."""
        self._is_managing_context = True
        return self

    def __exit__(
        self,
        exception_class: type[BaseException] | None,
        exception_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Finish the managed transaction context.

        Commits when the context exits normally. Rolls back and re-raises the original
        exception with its traceback when the managed block fails.

        Args:
            exception_class: Exception type raised by the managed block, if any.
            exception_value: Exception raised by the managed block, if any.
            traceback: Traceback associated with ``exception_value``.

        Raises:
            BaseException: Re-raises the exception from the managed block after rollback.
        """
        self._is_managing_context = False
        if exception_class is None:
            self.commit()
        else:
            self.rollback()
            raise exception_value.with_traceback(traceback)
