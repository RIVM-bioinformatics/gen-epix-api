"""
Unit tests for UserManager.auto_create_new_user().

Tests verify that the refactored implementation:
- Maintains all existing behavior (regression tests)
- Correctly implements the new root organization auto-creation feature
- Follows proper exception semantics and ordering
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain import exc, model
from gen_epix.commondb.services.user_manager import UserManager
from gen_epix.fastapp.enum import CrudOperation
from test.commondb.unit.services.auth_test_support import (
    CREATOR_USER_ID,
    DEFAULT_USER_EMAIL,
    ROOT_ORG_ID,
    ROOT_ROLE,
    AuthEnv,
    make_cdb_invitation,
    make_cdb_organization,
    make_cdb_user,
)
from test.util.mock_compat import Mock


@pytest.fixture(name="root_org_id")
def _root_org_id_fixture() -> UUID:
    """UUID for the configured root organization."""
    return UUID("00000000-0000-0000-0000-000000000001")


@pytest.fixture(name="root_org")
def _root_org_fixture(root_org_id: UUID) -> model.Organization:
    """Root organization model."""
    return model.Organization(
        id=root_org_id,
        name="Root Organization",
        code="ROOT_ORG",
    )


@pytest.fixture(name="other_org_id")
def _other_org_id_fixture() -> UUID:
    """UUID for a non-root organization."""
    return UUID("00000000-0000-0000-0000-000000000002")


@pytest.fixture(name="other_org")
def _other_org_fixture(other_org_id: UUID) -> model.Organization:
    """Non-root organization model."""
    return model.Organization(
        id=other_org_id,
        name="Other Organization",
        code="OTHER_ORG",
    )


@pytest.fixture(name="root_user")
def _root_user_fixture(root_org_id: UUID) -> model.User:
    """Root user model for root_cfg."""
    return model.User(
        id=uuid4(),
        key="root_key",
        email="root@example.org",
        name="Root User",
        is_active=True,
        roles={"COMMONDB_ROOT"},
        organization_id=root_org_id,
    )


@pytest.fixture(name="test_user_id")
def _test_user_id_fixture() -> UUID:
    """UUID for test user to be auto-created."""
    return UUID("00000000-0000-0000-0000-000000000010")


@pytest.fixture(name="claims_basic")
def _claims_basic_fixture() -> dict[str, Any]:
    """Basic claims for auto-create user."""
    return {
        "__key__": "testuser@example.org",
        "email": "testuser@example.org",
        "name": "Test User",
    }


@pytest.fixture(name="mock_organization_service")
def _mock_organization_service_fixture(root_org: model.Organization) -> Mock:
    """Mock BaseOrganizationService."""
    service = Mock()
    service.repository = Mock()
    service.app = Mock()
    service.app.impl = Mock()
    service.app.impl.get_mapped_class.side_effect = lambda cls: cls
    service.generate_id.side_effect = uuid4
    return service


@pytest.fixture(name="mock_rbac_service")
def _mock_rbac_service_fixture() -> Mock:
    """Mock BaseRbacService."""
    service = Mock()
    service.root_role = "COMMONDB_ROOT"
    service.guest_role = "COMMONDB_GUEST"
    service.get_roles.return_value = {
        "COMMONDB_ROOT",
        "COMMONDB_GUEST",
        "COMMONDB_ADMIN",
    }
    return service


def make_user_manager(
    organization_service: Mock,
    rbac_service: Mock,
    root_org: model.Organization,
    root_org_id: UUID,
    auto_created_user_cfg: dict[str, Any] | None = None,
) -> UserManager:
    """Factory to create UserManager with mocked dependencies."""
    root_cfg = {
        "organization": {
            "id": str(root_org_id),
            "name": root_org.name,
            "code": root_org.code,
        },
        "user": {
            "key": "root_key",
            "email": root_org.name,
            "name": "Root User",
        },
    }
    return UserManager(
        organization_service=organization_service,
        rbac_service=rbac_service,
        root_cfg=root_cfg,
        auto_created_user_cfg=auto_created_user_cfg,
    )


class TestAutoCreateNewUserRegressions:
    """Verify that existing behavior is preserved after refactoring."""

    def test_returns_none_when_config_not_provided(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """When auto_created_user_cfg is None, returns None without side effects."""
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=None,
        )
        result = user_manager.auto_create_new_user(claims_basic)
        assert result is None
        # Verify no repository interactions
        mock_organization_service.repository.uow.assert_not_called()

    def test_raises_when_non_root_org_does_not_exist(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        other_org_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Raises InitializationServiceError when org doesn't exist and

        org_id != root_org_id."""
        auto_cfg = {
            "organization_id": str(other_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )
        # Mock repository to indicate organization does not exist
        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )
        mock_organization_service.repository.crud.return_value = False

        with pytest.raises(exc.InitializationServiceError) as exc_info:
            user_manager.auto_create_new_user(claims_basic)
        assert "26baf193" in str(exc_info.value)

    def test_raises_when_user_already_exists(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Raises ServiceException when user already exists."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )
        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )
        # Organization exists
        mock_organization_service.repository.crud.side_effect = [
            True,  # organization exists
        ]
        # User already exists
        mock_organization_service.repository.is_existing_user_by_key.return_value = True

        with pytest.raises(exc.ServiceException) as exc_info:
            user_manager.auto_create_new_user(claims_basic)
        assert "98a3327c" in str(exc_info.value)

    def test_raises_when_construct_user_returns_none(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
    ) -> None:
        """Raises CredentialsAuthError when required key claim is missing."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )
        # Claims without __key__ to trigger construct failure
        claims_no_key = {"email": "test@example.org"}

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )
        # Organization exists
        mock_organization_service.repository.crud.side_effect = [
            True,  # organization exists
        ]
        # User does not exist
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )

        with pytest.raises(exc.CredentialsAuthError):
            user_manager.auto_create_new_user(claims_no_key)

    def test_creates_user_successfully_when_all_validations_pass(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Creates and returns a new user when all validations pass."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        # Organization exists
        mock_organization_service.repository.crud.side_effect = [
            True,  # EXISTS_ONE for org
            model.User(  # CREATE_ONE for user
                id=test_user_id,
                key=claims_basic["__key__"],
                email=claims_basic["email"],
                name=claims_basic["name"],
                is_active=True,
                roles={"COMMONDB_GUEST"},
                organization_id=root_org_id,
            ),
        ]
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )
        mock_organization_service.generate_id.return_value = test_user_id

        result = user_manager.auto_create_new_user(claims_basic)

        assert result is not None
        assert result.id == test_user_id
        assert result.key == claims_basic["__key__"]

    def test_generates_and_assigns_user_id_before_persistence(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Verifies the generated user ID is assigned before CRUD.CREATE."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        # Capture the user object passed to CREATE_ONE
        created_user = None

        def capture_crud(*args: Any, **kwargs: Any) -> Any:
            nonlocal created_user
            if args[3] == CrudOperation.CREATE_ONE:
                created_user = kwargs.get("objs") or args[4]
            elif args[3] == CrudOperation.EXISTS_ONE:
                return True
            return created_user

        mock_organization_service.repository.crud.side_effect = capture_crud
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )
        # Ensure generate_id returns the test_user_id consistently
        mock_organization_service.generate_id.side_effect = lambda: test_user_id

        user_manager.auto_create_new_user(claims_basic)

        assert created_user is not None
        assert created_user.id == test_user_id

    def test_verifies_repo_create_call_with_expected_user_object(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Verifies the repository CREATE call receives the expected user."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        expected_user = model.User(
            id=test_user_id,
            key=claims_basic["__key__"],
            email=claims_basic["email"],
            name=claims_basic["name"],
            is_active=True,
            roles={"COMMONDB_GUEST"},
            organization_id=root_org_id,
        )

        mock_organization_service.repository.crud.side_effect = [
            True,  # EXISTS_ONE for org
            expected_user,  # CREATE_ONE for user
        ]
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )
        mock_organization_service.generate_id.side_effect = lambda: test_user_id

        result = user_manager.auto_create_new_user(claims_basic)

        # Verify crud was called with CREATE_ONE and the user object
        create_calls = [
            x
            for x in mock_organization_service.repository.crud.call_args_list
            if x[0][3] == CrudOperation.CREATE_ONE
        ]
        assert len(create_calls) == 1
        assert create_calls[0][1]["objs"].key == expected_user.key
        assert create_calls[0][1]["objs"].email == expected_user.email
        assert create_calls[0][1]["objs"].id == test_user_id

        assert result is not None
        assert result.key == expected_user.key


class TestAutoCreateNewUserRootOrgFeature:
    """Verify the new root organization auto-creation feature."""

    def test_auto_creates_root_org_when_missing_and_org_id_matches_root(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """When root org doesn't exist and org_id == root_org_id, creates

        the root organization and proceeds with user creation."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        def crud_side_effect(*args: Any, **kwargs: Any) -> Any:
            operation = args[3]
            if operation == CrudOperation.EXISTS_ONE:
                return False
            if operation == CrudOperation.CREATE_ONE:
                # CREATE_ONE for organization
                if "objs" in kwargs and isinstance(kwargs["objs"], model.Organization):
                    return kwargs["objs"]
                # CREATE_ONE for user
                return kwargs.get("objs")
            return None

        mock_organization_service.repository.crud.side_effect = crud_side_effect
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )
        mock_organization_service.generate_id.side_effect = lambda: test_user_id

        result = user_manager.auto_create_new_user(claims_basic)

        assert result is not None
        assert result.id == test_user_id

        # Verify that organization CREATE was called
        create_org_calls = [
            x
            for x in mock_organization_service.repository.crud.call_args_list
            if x[0][3] == CrudOperation.CREATE_ONE
            and "objs" in x[1]
            and isinstance(x[1]["objs"], model.Organization)
        ]
        assert len(create_org_calls) == 1
        assert create_org_calls[0][1]["objs"].id == root_org_id

    def test_skips_org_creation_when_org_already_exists(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """When organization already exists, organization creation is

        skipped."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        def crud_side_effect(*args: Any, **kwargs: Any) -> Any:
            operation = args[3]
            if operation == CrudOperation.EXISTS_ONE:
                # Organization exists
                return True
            if operation == CrudOperation.CREATE_ONE:
                # Only user creation, not org
                return kwargs.get("objs")
            return None

        mock_organization_service.repository.crud.side_effect = crud_side_effect
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )
        mock_organization_service.generate_id.return_value = test_user_id

        result = user_manager.auto_create_new_user(claims_basic)

        assert result is not None

        # Verify that organization CREATE was NOT called
        create_org_calls = [
            x
            for x in mock_organization_service.repository.crud.call_args_list
            if x[0][3] == CrudOperation.CREATE_ONE
            and "objs" in x[1]
            and isinstance(x[1]["objs"], model.Organization)
        ]
        assert len(create_org_calls) == 0

    def test_org_validation_happens_before_user_existence_check(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        test_user_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Organization validation/creation happens before user existence

        check."""
        auto_cfg = {
            "organization_id": str(root_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        call_order = []

        def crud_side_effect(*args: Any, **kwargs: Any) -> Any:
            operation = args[3]
            if operation == CrudOperation.EXISTS_ONE:
                call_order.append("EXISTS_ONE_ORG")
                return True
            if operation == CrudOperation.CREATE_ONE:
                call_order.append("CREATE_ONE_USER")
                return kwargs.get("objs")
            return None

        def is_existing_user_side_effect(*args: Any, **kwargs: Any) -> bool:
            call_order.append("IS_EXISTING_USER")
            return False

        mock_organization_service.repository.crud.side_effect = crud_side_effect
        mock_organization_service.repository.is_existing_user_by_key.side_effect = (
            is_existing_user_side_effect
        )
        mock_organization_service.generate_id.return_value = test_user_id

        result = user_manager.auto_create_new_user(claims_basic)

        assert result is not None
        # Verify order: org EXISTS check must happen before user EXISTS check
        assert call_order.index("EXISTS_ONE_ORG") < call_order.index("IS_EXISTING_USER")

    def test_user_creation_not_attempted_if_org_creation_fails(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        other_org_id: UUID,
    ) -> None:
        """When organization creation fails, user creation is not

        attempted."""
        auto_cfg = {
            "organization_id": str(other_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        # Organization doesn't exist
        mock_organization_service.repository.crud.return_value = False
        mock_organization_service.repository.is_existing_user_by_key.return_value = (
            False
        )

        with pytest.raises(exc.InitializationServiceError):
            user_manager.auto_create_new_user({"__key__": "test@example.org"})

        # Verify only EXISTS_ONE was called, not CREATE_ONE
        crud_calls = mock_organization_service.repository.crud.call_args_list
        operations = [call[0][3] for call in crud_calls]
        assert CrudOperation.EXISTS_ONE in operations
        assert CrudOperation.CREATE_ONE not in operations

    def test_root_org_auto_create_with_non_root_org_id_still_raises(
        self,
        mock_organization_service: Mock,
        mock_rbac_service: Mock,
        root_org: model.Organization,
        root_org_id: UUID,
        other_org_id: UUID,
        claims_basic: dict[str, Any],
    ) -> None:
        """Even with auto-create feature, if org_id != root_org_id and

        org doesn't exist, still raises InitializationServiceError."""
        auto_cfg = {
            "organization_id": str(other_org_id),
            "roles": {"COMMONDB_GUEST"},
        }
        user_manager = make_user_manager(
            mock_organization_service,
            mock_rbac_service,
            root_org,
            root_org_id,
            auto_created_user_cfg=auto_cfg,
        )

        mock_uow = Mock()
        mock_organization_service.repository.uow.return_value.__enter__ = Mock(
            return_value=mock_uow
        )
        mock_organization_service.repository.uow.return_value.__exit__ = Mock(
            return_value=False
        )

        # Organization doesn't exist
        mock_organization_service.repository.crud.return_value = False

        with pytest.raises(exc.InitializationServiceError) as exc_info:
            user_manager.auto_create_new_user(claims_basic)
        assert "26baf193" in str(exc_info.value)

        # Verify no CREATE_ONE was called
        create_calls = [
            x
            for x in mock_organization_service.repository.crud.call_args_list
            if x[0][3] == CrudOperation.CREATE_ONE
        ]
        assert len(create_calls) == 0


class TestUpdateUserName:
    """Group tests for update user name."""

    def make_env_with_user(self, user: model.User) -> AuthEnv:
        """Build env with user."""
        return AuthEnv(initial_users=[user], with_http=False)

    def test_unchanged_name_returns_same_user(self) -> None:
        """Verify expected behavior for unchanged name returns same user."""
        user = make_cdb_user(name="John")
        env = self.make_env_with_user(user)
        returned = env.user_manager.update_user_name(user, "John")
        assert returned is user
        assert user.name == "John"

    def test_changed_name_is_returned(self) -> None:
        """Verify expected behavior for changed name is returned."""
        user = make_cdb_user(name="John")
        env = self.make_env_with_user(user)
        returned = env.user_manager.update_user_name(user, "Johnny")
        assert returned is not None
        assert returned.name == "Johnny"

    def test_empty_name_is_allowed(self) -> None:
        """Verify expected behavior for empty name is allowed."""
        user = make_cdb_user(name="John")
        env = self.make_env_with_user(user)
        returned = env.user_manager.update_user_name(user, "")
        assert returned is not None
        assert returned.name == ""

    def test_name_change_is_persisted(self) -> None:
        """Verify expected behavior for name change is persisted."""
        user = make_cdb_user(name="Original Name")
        env = self.make_env_with_user(user)
        env.user_manager.update_user_name(user, "Updated Name")
        stored = env.repo.get_user_by_key(DEFAULT_USER_EMAIL)
        assert stored is not None
        assert stored.name == "Updated Name"


class TestCreateNewUserFromToken:
    """Group tests for create new user from token."""

    INVITATION_TOKEN = "invitation-token-abc123"

    def make_invitation_env(self) -> tuple[AuthEnv, model.User]:
        """Build invitation env."""
        creator = make_cdb_user(user_id=CREATOR_USER_ID, email="creator@org.org")
        env = AuthEnv(initial_users=[creator], with_http=False)
        env.repo.add_organization(
            make_cdb_organization(ROOT_ORG_ID, "Root Organization", "ROOT")
        )
        return env, creator

    def add_invitation(
        self, env: AuthEnv, creator: model.User, token: str, email: str | None = None
    ) -> None:
        """Add invitation."""
        env.repo.add_invitation(
            make_cdb_invitation(
                invited_by_user_id=creator.id,
                organization_id=ROOT_ORG_ID,
                token=token,
                key=email,
            )
        )

    def make_pending_user(self, email: str = "newuser@org.org") -> model.User:
        """Build pending user."""
        return make_cdb_user(email=email, organization_id=ROOT_ORG_ID)

    def test_invitation_stores_user(self) -> None:
        """Verify expected behavior for invitation stores user."""
        env, creator = self.make_invitation_env()
        self.add_invitation(env, creator, self.INVITATION_TOKEN)
        user = self.make_pending_user()
        created = env.user_manager.create_new_user_from_token(
            user, self.INVITATION_TOKEN, created_by_user_id=creator.id
        )
        assert created is not None
        assert env.repo.user_exists_by_key(user.email)

    def test_created_user_is_retrievable(self) -> None:
        """Verify expected behavior for created user is retrievable."""
        env, creator = self.make_invitation_env()
        self.add_invitation(env, creator, self.INVITATION_TOKEN)
        user = self.make_pending_user("retrievable@org.org")
        env.user_manager.create_new_user_from_token(
            user, self.INVITATION_TOKEN, created_by_user_id=creator.id
        )
        retrieved = env.repo.get_user_by_key("retrievable@org.org")
        assert retrieved is not None
        assert retrieved.key == "retrievable@org.org"

    def test_duplicate_user_creation_is_rejected(self) -> None:
        """Verify expected behavior for duplicate user creation is rejected."""
        env, creator = self.make_invitation_env()
        self.add_invitation(env, creator, self.INVITATION_TOKEN)
        user = self.make_pending_user("duplicate@org.org")
        env.user_manager.create_new_user_from_token(
            user, self.INVITATION_TOKEN, created_by_user_id=creator.id
        )
        with pytest.raises(exc.UnauthorizedAuthError):
            env.user_manager.create_new_user_from_token(
                user, self.INVITATION_TOKEN, created_by_user_id=creator.id
            )

    def test_missing_invitation_is_rejected(self) -> None:
        """Verify expected behavior for missing invitation is rejected."""
        env, creator = self.make_invitation_env()
        user = self.make_pending_user()
        with pytest.raises(exc.UnauthorizedAuthError):
            env.user_manager.create_new_user_from_token(
                user,
                "missing-token",
                created_by_user_id=creator.id,
            )

    def test_missing_creator_is_rejected(self) -> None:
        """Verify expected behavior for missing creator is rejected."""
        env = AuthEnv(with_http=False)
        env.repo.add_organization(
            make_cdb_organization(ROOT_ORG_ID, "Root Organization", "ROOT")
        )
        user = self.make_pending_user()
        creator_id = uuid4()
        with pytest.raises(exc.UnauthorizedAuthError):
            env.user_manager.create_new_user_from_token(
                user,
                self.INVITATION_TOKEN,
                created_by_user_id=creator_id,
            )

    def test_creating_user_does_not_affect_other_users(self) -> None:
        """Verify expected behavior for creating user does not affect other users."""
        env, creator = self.make_invitation_env()
        other_user = make_cdb_user(email="other@org.org")
        env.repo.add_user(other_user)
        self.add_invitation(env, creator, self.INVITATION_TOKEN)
        env.user_manager.create_new_user_from_token(
            self.make_pending_user("brand-new@org.org"),
            self.INVITATION_TOKEN,
            created_by_user_id=creator.id,
        )
        assert env.repo.get_user_by_key("other@org.org") is other_user

    @pytest.mark.parametrize(
        "token",
        ["token-alpha", "token-beta", "00000000-0000-0000-0000-000000000000"],
        ids=["short_token", "another_token", "uuid_token"],
    )
    def test_accepts_various_token_formats(self, token: str) -> None:
        """Verify expected behavior for accepts various token formats."""
        env, creator = self.make_invitation_env()
        self.add_invitation(env, creator, token)
        created = env.user_manager.create_new_user_from_token(
            self.make_pending_user(f"{token}@org.org"),
            token,
            created_by_user_id=creator.id,
        )
        assert created is not None


class TestRootUserManagement:
    """Group tests for root user management."""

    def test_root_user_creation_persists_user_and_organization(self) -> None:
        """Verify expected behavior for root user creation persists user and
        organization."""
        env = AuthEnv(with_http=False)
        root_user = env.user_manager.create_root_user_from_claims({})
        assert env.repo.get_user_by_key(DEFAULT_USER_EMAIL) is root_user
        assert ROOT_ORG_ID in env.repo._orgs

    def test_root_user_creation_assigns_root_role(self) -> None:
        """Verify expected behavior for root user creation assigns root role."""
        env = AuthEnv(with_http=False)
        root_user = env.user_manager.create_root_user_from_claims({})
        assert ROOT_ROLE in root_user.roles

    def test_existing_root_user_is_detected(self) -> None:
        """Verify expected behavior for existing root user is detected."""
        user = make_cdb_user(email=DEFAULT_USER_EMAIL, roles={ROOT_ROLE})
        env = AuthEnv(initial_users=[user], with_http=False)
        assert env.user_manager.is_root_user(user)

    def test_regular_user_is_not_detected_as_root(self) -> None:
        """Verify expected behavior for regular user is not detected as root."""
        user = make_cdb_user(email=DEFAULT_USER_EMAIL)
        env = AuthEnv(initial_users=[user], with_http=False)
        assert not env.user_manager.is_root_user(user)

    def test_root_claim_matches_configured_identity(self) -> None:
        """Verify expected behavior for root claim matches configured identity."""
        env = AuthEnv(with_http=False)
        assert env.user_manager.is_root_user_claims({"__key__": DEFAULT_USER_EMAIL})

    def test_non_root_claim_does_not_match_configured_identity(self) -> None:
        """Verify expected behavior for non root claim does not match configured
        identity."""
        env = AuthEnv(with_http=False)
        assert not env.user_manager.is_root_user_claims(
            {"__key__": "unknown@other.org"}
        )
