"""Service implementations for the FastApp test domain."""

from gen_epix.fastapp.service import BaseService

from .command import (
    ModelOneOneCrudCommand,
    ModelOneTwoCrudCommand,
    ModelTwoOneCrudCommand,
    ModelTwoTwoCrudCommand,
)


class Service1(BaseService):
    """Register CRUD handlers for SERVICE1 models."""

    def register_handlers(self) -> None:
        self.app.register_handler(ModelOneOneCrudCommand, self.crud)
        self.app.register_handler(ModelOneTwoCrudCommand, self.crud)


class Service2(BaseService):
    """Register CRUD handlers for SERVICE2 models."""

    def register_handlers(self) -> None:
        self.app.register_handler(ModelTwoOneCrudCommand, self.crud)
        self.app.register_handler(ModelTwoTwoCrudCommand, self.crud)
