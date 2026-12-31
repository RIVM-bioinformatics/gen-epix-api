"""Tests for FastApp role-based access control behavior."""

import logging
import uuid
from collections.abc import Hashable
from enum import Enum
from typing import Any

import pytest

from gen_epix.fastapp import exc
from gen_epix.fastapp.enum import CrudOperation, PermissionTypeSet
from gen_epix.fastapp.model import CrudCommand, Model, Permission
from gen_epix.fastapp.model import User as ServiceUser
from gen_epix.fastapp.repositories.dict.repository import DictRepository
from gen_epix.fastapp.repository import BaseRepository
from gen_epix.fastapp.services.rbac import BaseRbacService as FastAppBaseRbacService
from test.fastapp.command import (
    ModelOneOneCrudCommand,
    ModelOneTwoCrudCommand,
    ModelTwoOneCrudCommand,
    ModelTwoTwoCrudCommand,
)
from test.fastapp.enum import ServiceType
from test.fastapp.model import DOMAIN, Model1_1, Model1_2, Model2_1, Model2_2
from test.fastapp.service_test_client import ServiceTestClient
from test.fastapp.user_manager import UserManager


class Role(Enum):
    """Roles used to test role-based access control."""

    ROOT = "ROOT"
    ADMIN = "ADMIN"
    WRITER = "WRITER"
    READER = "READER"
    TEST = "TEST"


class User(ServiceUser):
    """User model with an associated set of test roles."""

    id: uuid.UUID
    name: str
    email: str
    roles: set[Role]

    def get_key(self) -> str:
        return self.email


class BaseRbacService(FastAppBaseRbacService):
    """RBAC service that returns roles from the test user model."""

    def retrieve_user_roles(self, user: User) -> set[Hashable]:
        return user.roles

    def retrieve_user_is_root(self, user: User) -> bool:
        return Role.ROOT in user.roles


class RBACTestClient(ServiceTestClient):
    """Create a test client configured with role-based permissions."""

    def __init__(
        self,
        repository_class: type[BaseRepository],
        logger: logging.Logger | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(repository_class, logger=logger, **kwargs)
        # Create RBAC service
        rbac_service = BaseRbacService(self.app, service_type=ServiceType.RBAC)
        rbac_service.register_handlers()
        for permission in rbac_service.app.domain.get_permissions_for_command(
            ModelOneOneCrudCommand
        ):
            rbac_service.register_permission_without_rbac(permission)

        # Register roles and policies
        def get_permissions(
            command_class: type[CrudCommand], permission_type_set: PermissionTypeSet
        ) -> set[Permission]:
            return set(
                rbac_service.app.domain.get_permissions_for_command(
                    command_class,
                    frozen=False,
                    permission_type_set=permission_type_set,
                )
            )

        command_classes = {
            ModelOneTwoCrudCommand,
            ModelTwoOneCrudCommand,
            ModelTwoTwoCrudCommand,
        }
        permission_map: dict[Role, set] = {
            Role.READER: set.union(
                *[get_permissions(x, PermissionTypeSet.R) for x in command_classes]
            ),
            Role.WRITER: set.union(
                *[get_permissions(x, PermissionTypeSet.CU) for x in command_classes]
            ),
            Role.ADMIN: set.union(
                *[get_permissions(x, PermissionTypeSet.D) for x in command_classes]
            ),
            Role.ROOT: set(self.app.domain.permissions),
        }
        permission_map[Role.WRITER].update(permission_map[Role.READER])
        permission_map[Role.ADMIN].update(permission_map[Role.WRITER])
        for role, permissions in permission_map.items():
            rbac_service.register_role(role, permissions)
        rbac_service.register_rbac_policies()
        # Set attributes
        self.rbac_service = rbac_service
        self.user_manager = UserManager(user_class=User)
        self.app.user_manager = self.user_manager
        self.users_by_role: dict[Role, list[User]] = {role: [] for role in Role}
        # Create users
        for i, role in enumerate(Role):
            claims = self.get_user(i, {role}).model_dump()
            if role == Role.ROOT:
                user = self.user_manager.create_root_user_from_claims(claims)
            else:
                user = self.user_manager.auto_create_new_user(claims)
            self.users_by_role[role].append(user)
        # Create some objs
        self.create_all_fixture_model_instances(self.users_by_role[Role.ROOT][0].id)

    def get_user(self, user_idx: int, roles: set[Role]) -> User:
        """Create a test user with the requested roles."""
        if user_idx < 0:
            user_idx = len(self.user_ids) + user_idx
        return User(
            id=self.user_ids[user_idx],
            name=f"user{user_idx}",
            email=f"user{user_idx}@test.org",
            roles=roles,
        )

    def create_one(self, model_class: type[Model], user: User | None) -> CrudCommand:
        """Create one model instance as the selected user."""
        crud_command_class = self.app.domain.get_crud_command_for_model(model_class)
        obj = self.get_model_instance_for_class(model_class, set_id=False)
        if isinstance(obj, Model1_2):
            obj.model1_1_id = list(self.df[Model1_1].values())[0].id
        elif isinstance(obj, Model2_1):
            obj.model1_2_id = list(self.df[Model1_2].values())[0].id
        elif isinstance(obj, Model2_2):
            obj.model2_1_id = list(self.df[Model2_1].values())[0].id
        instance_created = self.app.handle(
            crud_command_class(user=user, objs=obj, operation=CrudOperation.CREATE_ONE)
        )
        return instance_created

    def read_one(self, model_class: type[Model], user: User | None) -> Model:
        """Read one model instance as the selected user."""
        crud_command_class = self.app.domain.get_crud_command_for_model(model_class)
        obj = list(self.df[model_class].values())[0]
        instance_read = self.app.handle(
            crud_command_class(
                user=user, obj_ids=obj.get_id(), operation=CrudOperation.READ_ONE
            )
        )
        return instance_read

    def update_one(self, obj: Model, user: User | None) -> Model:
        """Update one model instance as the selected user."""
        crud_command_class = self.app.domain.get_crud_command_for_model(type(obj))

        def update_link(current_id, available_ids):
            for id_ in available_ids:
                if id_ != current_id:
                    return id_
            raise ValueError("No available ids")

        if isinstance(obj, Model1_2):
            obj.model1_1_id = update_link(
                obj.model1_1_id, list(self.df[Model1_1].keys())
            )
        elif isinstance(obj, Model2_1):
            obj.model1_2_id = update_link(
                obj.model1_2_id, list(self.df[Model1_2].keys())
            )
        elif isinstance(obj, Model2_2):
            obj.model2_1_id = update_link(
                obj.model2_1_id, list(self.df[Model2_1].keys())
            )
        instance_updated = self.app.handle(
            crud_command_class(user=user, objs=obj, operation=CrudOperation.UPDATE_ONE)
        )
        return instance_updated

    def delete_one(self, obj: Model, user: User | None) -> None:
        """Delete one model instance as the selected user."""
        crud_command_class = self.app.domain.get_crud_command_for_model(type(obj))
        self.app.handle(
            crud_command_class(
                user=user, obj_ids=obj.id, operation=CrudOperation.DELETE_ONE
            )
        )


@pytest.fixture(scope="module", name="env")
def get_test_client() -> RBACTestClient:
    """Provide the shared RBAC test client."""
    return RBACTestClient.get_test_client(DictRepository, domain=DOMAIN)


@pytest.mark.scenario_ids("TC-SEC-28-05")
class TestRBAC:
    """Verify command permissions for users with different roles."""

    def test_get_user_roles(self, env: RBACTestClient) -> None:
        """Return each role assigned to a user."""
        for role in Role:
            for user in env.users_by_role[role]:
                assert role in env.rbac_service.retrieve_user_roles(user)

    def test_create_one(self, env: RBACTestClient) -> None:
        """Allow or deny create operations according to the user's role."""
        for role in Role:
            user = env.users_by_role[role][0]
            # No RBAC policy on ModelOneOneCrudCommand
            env.create_one(Model1_1, user=user)
            # RBAC policy on other commands
            for command_class in [Model1_2, Model2_1, Model2_2]:
                if role in {Role.READER, Role.TEST}:
                    with pytest.raises(Exception):
                        env.create_one(command_class, user=user)
                else:
                    env.create_one(command_class, user=user)

    def test_read_one(self, env: RBACTestClient) -> None:
        """Allow or deny read operations according to the user's role."""
        for role in Role:
            user = env.users_by_role[role][0]
            # No RBAC policy on ModelOneOneCrudCommand
            env.read_one(Model1_1, user=user)
            for model_class in [Model1_2, Model2_1, Model2_2]:
                if role in {Role.TEST}:
                    with pytest.raises(Exception):
                        env.read_one(model_class, user=user)
                else:
                    env.read_one(model_class, user=user)

    def test_update_one(self, env: RBACTestClient) -> None:
        """Allow or deny update operations according to the user's role."""
        for role in Role:
            user = env.users_by_role[role][0]
            # No RBAC policy on ModelOneOneCrudCommand
            obj = env.create_one(Model1_1, user=user)
            env.update_one(obj, user=user)
            for model_class in [Model1_2, Model2_1, Model2_2]:
                if role in {Role.READER, Role.TEST}:
                    obj = list(env.df[model_class].values())[0]
                    with pytest.raises(exc.UnauthorizedAuthError):
                        env.update_one(obj, user=user)
                else:
                    obj = env.create_one(model_class, user=user)
                    env.update_one(obj, user=user)

    def test_delete_one(self, env: RBACTestClient) -> None:
        """Allow or deny delete operations according to the user's role."""
        for role in Role:
            user = env.users_by_role[role][0]
            # No RBAC policy on ModelOneOneCrudCommand
            obj = env.create_one(Model1_1, user=user)
            env.delete_one(obj, user=user)
            for model_class in [Model1_2, Model2_1, Model2_2]:
                if role in {Role.WRITER, Role.READER, Role.TEST}:
                    obj = list(env.df[model_class].values())[0]
                    with pytest.raises(exc.UnauthorizedAuthError):
                        env.delete_one(obj, user=user)
                else:
                    obj = env.create_one(model_class, user=user)
                    env.delete_one(obj, user=user)

    def test_create_role(self, env: RBACTestClient) -> None:
        """Apply a newly registered role's command permissions."""
        role = Role.TEST
        permissions = env.app.domain.get_permissions_for_command(
            ModelOneTwoCrudCommand, frozen=False
        )
        permissions.update(
            env.app.domain.get_permissions_for_command(
                ModelTwoOneCrudCommand, permission_type_set=PermissionTypeSet.C
            )
        )
        env.rbac_service.register_role(role, permissions)
        user = env.get_user(-1, {role})
        # No RBAC policy on ModelOneOneCrudCommand
        obj = env.create_one(Model1_1, user=user)
        env.read_one(Model1_1, user=user)
        env.update_one(obj, user=user)
        env.delete_one(obj, user=user)
        # RBAC policy on ModelOneTwoCrudCommand, role allows every operation
        obj = env.create_one(Model1_2, user=user)
        env.read_one(Model1_2, user=user)
        env.update_one(obj, user=user)
        env.delete_one(obj, user=user)
        # RBAC policy on ModelTwoOneCrudCommand, role allows only create operation
        obj = env.create_one(Model2_1, user=user)
        with pytest.raises(Exception):
            env.read_one(Model2_1, user=user)
        with pytest.raises(Exception):
            env.update_one(obj, user=user)
        with pytest.raises(Exception):
            env.delete_one(obj, user=user)
        # RBAC policy on ModelTwoTwoCrudCommand, role allows no operations
        with pytest.raises(Exception):
            obj = env.create_one(Model2_2, user=user)

    def test_update_role(self, env: RBACTestClient) -> None:
        """Apply updated permissions to an existing role."""
        # Update role permissions
        role = Role.TEST
        permissions = set(env.rbac_service.permissions_by_role[Role.TEST])
        permissions.update(
            env.app.domain.get_permissions_for_command(
                ModelTwoTwoCrudCommand, permission_type_set=PermissionTypeSet.C
            )
        )
        env.rbac_service.register_role(role, permissions)
        user = env.get_user(-1, {role})
        # RBAC policy on ModelTwoTwoCrudCommand, role allows only create operation
        obj = env.create_one(Model2_2, user=user)
        with pytest.raises(Exception):
            env.read_one(Model2_2, user=user)
        with pytest.raises(Exception):
            env.update_one(obj, user=user)
        with pytest.raises(Exception):
            env.delete_one(obj, user=user)
