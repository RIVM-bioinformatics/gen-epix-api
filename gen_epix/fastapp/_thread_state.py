"""Thread-local state containers."""

from threading import local


class ThreadStack[Item](local):
    """Store a separate nesting stack per thread and per owning instance."""

    def __init__(self) -> None:
        self.stack: list[Item] = []
