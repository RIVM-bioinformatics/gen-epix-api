"""Command classes and registrations for the FastApp test domain."""

from typing import ClassVar

from gen_epix import fastapp
from gen_epix.fastapp.model import CrudCommand

from . import enum
from .model import DOMAIN, Model1_1, Model1_2, Model2_1, Model2_2


class ModelOneOneCrudCommand(CrudCommand):
    """CRUD command for the first SERVICE1 model."""

    MODEL_CLASS: ClassVar = Model1_1


class ModelOneTwoCrudCommand(CrudCommand):
    """CRUD command for the second SERVICE1 model."""

    MODEL_CLASS: ClassVar = Model1_2


class ModelTwoOneCrudCommand(CrudCommand):
    """CRUD command for the first SERVICE2 model."""

    MODEL_CLASS: ClassVar = Model2_1


class ModelTwoTwoCrudCommand(CrudCommand):
    """CRUD command for the second SERVICE2 model."""

    MODEL_CLASS: ClassVar = Model2_2


COMMANDS_BY_SERVICE_TYPE: dict[enum.ServiceType, set[type[fastapp.Command]]] = {
    enum.ServiceType.SERVICE1: {
        ModelOneOneCrudCommand,
        ModelOneTwoCrudCommand,
    },
    enum.ServiceType.SERVICE2: {
        ModelTwoOneCrudCommand,
        ModelTwoTwoCrudCommand,
    },
}

for service_type, command_classes in COMMANDS_BY_SERVICE_TYPE.items():
    for command_class in command_classes:
        DOMAIN.register_command(command_class, service_type=service_type)
