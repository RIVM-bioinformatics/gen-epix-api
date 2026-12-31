"""CommonDB test support for integration build_db create."""

import datetime

import pytest

from gen_epix.commondb.domain import exc, model
from gen_epix.commondb.test.test_client import TestClient as Env
from test.commondb.integration.build_db.base import (
    DEFAULT_CREATED_AT,
    SKIP_RAISE,
)


@pytest.mark.scenario_ids(
    "TC-RBAC-01-01",
    "TC-RBAC-03-01",
    "TC-RBAC-03-09",
    "TC-RBAC-01-13",
    "TC-RBAC-01-15",
    "TC-RBAC-02-10",
    "TC-RBAC-02-12",
    "TC-RBAC-03-05",
    "TC-RBAC-03-07",
)
class TestCreate:
    # CREATE tests

    """Group tests for create."""

    def test_create_user_first_root(self, env: Env) -> None:
        # Create a first root user and organization
        """Verify expected behavior for create user first root."""
        user: model.User = env.retrieve_user_by_key("root1_1@org1.org")  # type: ignore[assignment]
        user.name = "root1_1"
        env.set_obj(user)
        env.set_obj(
            env.read_one_by_property("root1_1", model.Organization, "name", "org1")
        )

    def test_create_user_additional_root(self, env: Env) -> None:
        # Create additional root user, including in a different organization
        """Verify expected behavior for create user additional root."""
        env.invite_and_register_user("root1_1", "root1_2")
        env.create_organization("root1_2", "org2")
        env.create_organization("root1_2", "org3")
        env.invite_and_register_user("root1_2", "root2_1")
        env.invite_and_register_user("root1_2", "root2_2")

    def test_create_user_app_admin(self, env: Env) -> None:
        # Create invitations for app_admin as root
        """Verify expected behavior for create user app admin."""
        env.invite_and_register_user("root1_1", "app_admin1_1")
        env.invite_and_register_user("root2_1", "app_admin1_2")
        env.invite_and_register_user("root1_2", "app_admin2_1")
        env.invite_and_register_user("root2_2", "app_admin2_2")
        env.invite_and_register_user("root1_2", "app_admin3_1")
        env.invite_and_register_user("root2_2", "app_admin3_2")

    def test_create_user_organization(self, env: Env) -> None:
        # Create organizations as root and app_admin
        """Verify expected behavior for create user organization."""
        env.create_organization("root1_2", "org4")
        env.create_organization("app_admin1_2", "org5")
        env.create_organization("app_admin2_1", "org6")
        if env.verbose:
            env.print_organizations()

    def test_create_user_refdata_admin(self, env: Env) -> None:
        # Create refdata_admin as root and app_admin
        """Verify expected behavior for create user refdata admin."""
        env.invite_and_register_user("root2_1", "refdata_admin1_1")
        env.invite_and_register_user("app_admin2_1", "refdata_admin1_2")
        env.invite_and_register_user("app_admin1_1", "refdata_admin2_1")
        env.invite_and_register_user("app_admin1_2", "refdata_admin2_2")

    def test_create_user_org_admin(self, env: Env) -> None:
        # Create org_admin as root and app_admin
        """Verify expected behavior for create user org admin."""
        env.invite_and_register_user("root2_1", "org_admin1_1")
        env.invite_and_register_user("app_admin2_1", "org_admin1_2")
        env.invite_and_register_user("app_admin1_1", "org_admin2_1")
        env.invite_and_register_user("app_admin1_2", "org_admin2_2")
        env.invite_and_register_user("app_admin1_1", "org_admin3_1")
        env.invite_and_register_user("app_admin1_2", "org_admin3_2")
        env.invite_and_register_user("app_admin2_1", "org_admin4_1")
        env.invite_and_register_user("app_admin2_2", "org_admin4_2")
        env.invite_and_register_user("app_admin3_1", "org_admin5_1")
        env.invite_and_register_user("app_admin3_2", "org_admin5_2")

    def test_create_org_admin_policy(self, env: Env) -> None:
        # Add org_admin policy
        """Verify expected behavior for create org admin policy."""
        env.create_org_admin_policy("root1_1", "app_admin1_1", "org5")
        env.create_org_admin_policy("root2_1", "org_admin1_1", "org1")
        env.create_org_admin_policy("app_admin1_1", "app_admin2_1", "org5")
        env.create_org_admin_policy("app_admin2_1", "org_admin2_1", "org2")
        env.create_org_admin_policy("app_admin3_1", "org_admin3_1", "org1")
        env.create_org_admin_policy("app_admin3_1", "org_admin3_1", "org2")
        env.create_org_admin_policy("app_admin3_1", "org_admin3_1", "org3")
        env.create_org_admin_policy("app_admin3_1", "org_admin4_1", "org3")
        env.create_org_admin_policy("app_admin3_1", "org_admin4_1", "org4")
        env.create_org_admin_policy("app_admin3_1", "org_admin4_1", "org5")
        env.create_org_admin_policy("app_admin3_1", "org_admin5_1", "org5")
        if env.verbose:
            env.print_org_admin_policies()

    def test_create_user_org_user(self, env: Env) -> None:
        # Create org_user as root, app_admin and org_admin
        """Verify expected behavior for create user org user."""
        env.invite_and_register_user("root1_1", "org_user1_1")
        env.invite_and_register_user("root1_1", "org_user1_2")
        env.invite_and_register_user("root2_1", "org_user1_3")
        env.invite_and_register_user("app_admin1_1", "org_user2_1")
        env.invite_and_register_user("org_admin3_1", "org_user2_2")
        env.invite_and_register_user("org_admin3_1", "org_user2_3")
        env.invite_and_register_user("org_admin3_1", "org_user3_1")
        env.invite_and_register_user("org_admin4_1", "org_user3_2")
        env.invite_and_register_user("org_admin4_1", "org_user3_3")
        env.invite_and_register_user("org_admin4_1", "org_user4_1")
        env.invite_and_register_user("org_admin4_1", "org_user4_2")
        env.invite_and_register_user("org_admin4_1", "org_user4_3")
        env.invite_and_register_user("org_admin4_1", "org_user5_1")
        env.invite_and_register_user("org_admin5_1", "org_user5_2")
        env.invite_and_register_user("org_admin5_1", "org_user5_3")

    def test_create_user_guest(self, env: Env) -> None:
        # Create guest as root, app_admin and org_admin
        """Verify expected behavior for create user guest."""
        env.invite_and_register_user("root1_1", "guest1_1")
        env.invite_and_register_user("root2_1", "guest1_2")
        env.invite_and_register_user("app_admin1_1", "guest2_1")
        env.invite_and_register_user("app_admin1_2", "guest2_2")
        env.invite_and_register_user("org_admin3_1", "guest3_1")
        env.invite_and_register_user("org_admin4_1", "guest3_2")
        if env.verbose:
            env.print_users()

    def test_create_identifier_issuer(self, env: Env) -> None:
        # Create identifier issuers as root and app_admin
        """Verify expected behavior for create identifier issuer."""
        env.create_identifier_issuer("root1_1", "identifier_issuer1")
        env.create_identifier_issuer("app_admin1_1", "identifier_issuer2")
        env.create_identifier_issuer("app_admin2_1", "identifier_issuer3")
        if env.verbose:
            env.print_identifier_issuers()

    def test_create_organization_identifier_issuer_link(self, env: Env) -> None:
        # Create guest as root, app_admin
        """Verify expected behavior for create organization identifier issuer link."""
        env.create_organization_identifier_issuer_link(
            "root1_1", "org1", "identifier_issuer1"
        )
        env.create_organization_identifier_issuer_link(
            "app_admin1_1", "org1", "identifier_issuer2"
        )
        env.create_organization_identifier_issuer_link(
            "app_admin2_1", "org2", "identifier_issuer2"
        )

    @pytest.mark.skipif(SKIP_RAISE, reason="Skipped to facilitate debugging")
    def test_create_user_raise(self, env: Env) -> None:
        # Invite user by admin
        """Verify expected behavior for create user raise."""
        with pytest.raises(exc.UnauthorizedAuthError):
            env.invite_and_register_user("org_admin1_1", "root1_11")
        with pytest.raises(exc.UnauthorizedAuthError):
            env.invite_and_register_user("org_admin1_1", "app_admin1_11")
        with pytest.raises(exc.UnauthorizedAuthError):
            env.invite_and_register_user("org_admin1_1", "refdata_admin1_11")
        for exec_user in ["org_user1_1", "guest1_1"]:
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "root1_11")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "app_admin1_11")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "refdata_admin1_11")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "org_admin1_11")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "org_user1_11")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.invite_and_register_user(exec_user, "guest1_11")
        # Invite user by org admin
        with pytest.raises(exc.UnauthorizedAuthError):
            env.invite_and_register_user("org_admin1_1", "app_admin1_1")

    @pytest.mark.skipif(SKIP_RAISE, reason="Skipped to facilitate debugging")
    def test_create_organization_raise(self, env: Env) -> None:
        # Check if non-root, non-app_admin users cannot create an organization
        """Verify expected behavior for create organization raise."""
        with pytest.raises(exc.UnauthorizedAuthError):
            env.create_organization("org_admin1_1", "org11")
        with pytest.raises(exc.UnauthorizedAuthError):
            env.create_organization("refdata_admin1_1", "org11")
        with pytest.raises(exc.UnauthorizedAuthError):
            env.create_organization("org_user1_1", "org11")
        with pytest.raises(exc.UnauthorizedAuthError):
            env.create_organization("guest1_1", "org11")

    @pytest.mark.skipif(SKIP_RAISE, reason="Skipped to facilitate debugging")
    def test_create_org_admin_policy_raise(self, env: Env) -> None:
        """Verify expected behavior for create org admin policy raise."""
        for exec_user in [
            "org_admin1_1",
            "refdata_admin1_1",
            "org_user1_1",
            "guest1_1",
        ]:
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "root2_1", "org1")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "app_admin2_1", "org1")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "refdata_admin2_1", "org1")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "org_admin2_1", "org1")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "org_user2_1", "org1")
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_org_admin_policy(exec_user, "guest2_1", "org1")

    def test_create_identifier_issuer_raise(self, env: Env) -> None:
        # Check if non-root, non-app_admin users cannot create an identifier issuer
        """Verify expected behavior for create identifier issuer raise."""
        for exec_user in [
            "org_admin1_1",
            "refdata_admin1_1",
            "org_user1_1",
            "guest1_1",
        ]:
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_identifier_issuer(exec_user, "identifier_issuer11")

    def test_create_organization_identifier_issuer_link_raise(self, env: Env) -> None:
        # Check if non-root, non-app_admin users cannot create an organization identifier issuer link
        """Verify expected behavior for create organization identifier issuer link
        raise."""
        for exec_user in [
            "org_admin1_1",
            "refdata_admin1_1",
            "org_user1_1",
            "guest1_1",
        ]:
            with pytest.raises(exc.UnauthorizedAuthError):
                env.create_organization_identifier_issuer_link(
                    exec_user, "org1", "identifier_issuer1"
                )

    @pytest.mark.skipif(SKIP_RAISE, reason="Skipped to facilitate debugging")
    def test_create_object_already_exists(self, env: Env) -> None:
        # Organization already exists
        """Verify expected behavior for create object already exists."""
        with pytest.raises(exc.UniqueConstraintViolationError):
            env.create_organization("root2_2", "org2")
        # User already exists
        with pytest.raises(exc.UserAlreadyExistsAuthError):
            env.invite_and_register_user("root1_2", "root2_1")
        with pytest.raises(exc.UserAlreadyExistsAuthError):
            env.invite_and_register_user("app_admin1_1", "org_admin2_1")
        # Organization admin policy already exists
        with pytest.raises(exc.UniqueConstraintViolationError):
            env.create_org_admin_policy("app_admin1_1", "org_admin1_1", "org1")

    @pytest.mark.skipif(SKIP_RAISE, reason="Skipped to facilitate debugging")
    def test_create_object_invalid_reference(self, env: Env) -> None:
        # User.organization does not exist
        """Verify expected behavior for create object invalid reference."""
        with pytest.raises(exc.InvalidIdsError):
            env.invite_and_register_user(
                "root1_1", "root11_1", set_dummy_organization=True
            )
        # UserInvitation.token is invalid
        with pytest.raises(exc.UnauthorizedAuthError):
            env.invite_and_register_user("root1_1", "root1_11", set_dummy_token=True)
        # TODO: OrganizationAdminPolicy.user does not exist

    def test_openapi_json_endpoint(self, env: Env) -> None:
        """Verify expected behavior for openapi json endpoint."""
        if not env.use_endpoints:
            pytest.skip("Skipped endpoint tests")
        assert env.endpoint_test_client is not None, "EndpointTestClient not provided"
        response = env.endpoint_test_client.test_client.get("/openapi.json")

        assert response.status_code == 200
        data = response.json()

        assert isinstance(data, dict), "OpenAPI response is not JSON dict"
        assert "openapi" in data and "paths" in data

    # We don't need a datacollection as setup for commondb tests
    # we are only testing the policy that sets created/modified metadata on create/update operations
    def test_create_data_collection_with_override_of_metadat(self, env: Env) -> None:
        """Verify expected behavior for create data collection with override of
        metadat."""
        if not env.use_endpoints:
            pytest.skip("Skipped endpoint tests")

        created_at = datetime.datetime(2025, 1, 1, tzinfo=datetime.UTC)
        modified_at = datetime.datetime(2025, 6, 1, tzinfo=datetime.UTC)
        # Override modified_by to be a different user to verify that the value set by the test client
        # is not being overridden by the policy,
        # since root user should bypass the policy and keep the values provided in the command.
        app_admin_user: model.User = env.get_obj(model.User, "app_admin1_2")  # type: ignore[assignment]
        modified_by = app_admin_user.id

        # Create data collection as root and app_admin
        dc1 = env.create_data_collection(
            "root1_1",
            "data_collection1",
            created_at=created_at,
            modified_at=modified_at,
            modified_by=modified_by,
        )

        if env.verbose:
            print(dc1.created_at)
            print(dc1.modified_at)
            print(dc1.modified_by)

        assert dc1.created_at == created_at, (
            "created_at should be set to the fixed value provided in the command for root user"
        )
        assert dc1.modified_at == modified_at, (
            "modified_at should be set to the fixed value provided in the command for root user"
        )
        assert dc1.modified_by == modified_by, (
            "modified_by should be set to the user specified in the command for root user"
        )

        dc2 = env.create_data_collection("app_admin1_2", "data_collection2")

        if env.verbose:
            print(dc2.created_at)
            print(dc2.modified_at)
            print(dc2.modified_by)

        # app_admin1_2 should not bypass the policy
        assert dc2.created_at is not None and dc2.created_at != DEFAULT_CREATED_AT, (
            "created_at should be set to the fixed value provided in the command for app_admin user since app_admin should bypass the policy and keep the values provided in the command"
        )
        assert dc2.modified_at is not None and dc2.modified_at != DEFAULT_CREATED_AT, (
            "modified_at should be set to the fixed value provided in the command for app_admin user since app_admin should bypass the policy and keep the values provided in the command"
        )
        assert dc2.modified_by == app_admin_user.id, (
            "modified_by should be set to the user specified in the command for app_admin"
        )

        if env.verbose:
            env.print_data_collections()
