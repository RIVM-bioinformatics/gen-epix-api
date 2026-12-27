"""Enums used by the FastApp test domain."""

from enum import Enum


class ServiceType(Enum):
    """Service types available in the FastApp test domain."""

    AUTH = "AUTH"
    RBAC = "RBAC"
    SERVICE1 = "Service1"
    SERVICE2 = "Service2"


class TestType(Enum):
    """Test categories used to select a FastApp test client."""

    SERVICE_SERVICE_PERFORMANCE_REPOSITORY = "SERVICE_SERVICE_PERFORMANCE_REPOSITORY"
    SERVICE_SERVICE_UNIT_REPOSITORY = "SERVICE_SERVICE_UNIT_REPOSITORY"
