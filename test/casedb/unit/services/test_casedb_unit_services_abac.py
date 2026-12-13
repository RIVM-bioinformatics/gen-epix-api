"""
Unit tests for AbacService.

The tests cover policy registration, case ABAC resolution, and organization updates,
including caching, user changes, and policy transfers.
"""

from __future__ import annotations

# pylint: disable=protected-access  # Tests exercise service internals and cache hooks.
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from gen_epix.casedb.domain import command, enum, exc, model
from gen_epix.casedb.domain.service.abac import BaseAbacService
from gen_epix.casedb.policies.case_abac_policy import CaseAbacPolicy
from gen_epix.casedb.services.abac import AbacService
from gen_epix.commondb.domain.enum import RoleSet as CommonRoleSet
from gen_epix.commondb.domain.model.organization import User as OrgUser
from gen_epix.fastapp import EventTiming
from gen_epix.filter import CompositeFilter, UuidSetFilter

# pylint: disable=wrong-import-order  # Pylint misclassifies local test imports.
from test.util.mock_compat import MagicMock, Mock, patch

# pylint: enable=wrong-import-order


# Shared pytest fixtures store IDs and services on the test instance.
# pylint: disable=too-many-instance-attributes
class BaseAbacTestCase:
    """Base test case with common fixtures and utilities."""

    # Pytest invokes setup_method instead of a unittest constructor.
    # pylint: disable=attribute-defined-outside-init
    def setup_method(self) -> None:
        """Set up test fixtures."""
        self.user_id = UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
        self.org_id = UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
        self.new_org_id = UUID("cccccccc-cccc-cccc-cccc-cccccccccccc")
        self.case_type_id = UUID("11111111-1111-1111-1111-111111111111")
        self.data_collection_id = UUID("22222222-2222-2222-2222-222222222222")
        self.case_type_set_id = UUID("33333333-3333-3333-3333-333333333333")
        self.read_col_set_id = UUID("44444444-4444-4444-4444-444444444444")
        self.write_col_set_id = UUID("55555555-5555-5555-5555-555555555555")
        self.col_id_1 = UUID("66666666-6666-6666-6666-666666666661")
        self.col_id_2 = UUID("66666666-6666-6666-6666-666666666662")
        self.col_id_3 = UUID("66666666-6666-6666-6666-666666666663")
        self.from_data_collection_id = UUID("77777777-7777-7777-7777-777777777777")

        self.app = self._create_app_mock()
        self.repository = Mock()
        uow = Mock()
        uow.__enter__ = Mock(return_value=uow)
        uow.__exit__ = Mock(return_value=None)
        self.repository.uow.return_value = uow
        self.repository.crud = Mock()
        self.case_repository = Mock()
        case_uow = Mock()
        case_uow.__enter__ = Mock(return_value=case_uow)
        case_uow.__exit__ = Mock(return_value=None)
        self.case_repository.uow.return_value = case_uow
        self.app.impl.repositories = {enum.ServiceType.CASE: self.case_repository}
        self.service: AbacService = AbacService(
            app=self.app, repository=self.repository
        )
        self.service.app.handle = Mock()  # type: ignore[method-assign]

        # Clear caches to ensure clean test state (class-level caches shared across instances)
        AbacService._get_case_abac_cached.cache_clear()  # type: ignore[attr-defined]  # pylint: disable=no-member
        AbacService._get_ref_data_access_cached.cache_clear()  # type: ignore[attr-defined]  # pylint: disable=no-member

        self.service.role_set_map = {
            CommonRoleSet.GE_APP_ADMIN: {"APP_ADMIN"},  # type: ignore[dict-item]
        }

    # Helpers

    def _create_app_mock(self) -> Any:
        """Create a minimal App mock compatible with AbacService __init__ and tests."""
        # Impl with identity mapper and empty role maps
        impl = SimpleNamespace(
            get_mapped_class=lambda cls: cls,
            role_map={},
            role_set_map={},
        )
        # Domain with required methods
        domain = SimpleNamespace(
            register_service_type=Mock(),
            get_service_types=Mock(return_value=[]),
            get_crud_commands_for_service_type=Mock(return_value=[]),
            get_model_links=Mock(return_value={}),
        )
        app = SimpleNamespace(
            impl=impl,
            domain=domain,
            register_handler=Mock(),
            register_policy=Mock(),
            register_cache_invalidator=Mock(),
            set_auto_invalidate_cache=Mock(),
            handle=Mock(),
            generate_id=Mock(return_value="svc-id"),
            generate_timestamp=Mock(return_value=0),
            create_log_message=Mock(return_value=""),
            get_feature_flag=Mock(return_value=False),
        )
        return app

    def create_cmd_with_user(self, user_id: UUID | None) -> Any:
        """Create a command-like object with a .user containing an id."""
        return SimpleNamespace(user=SimpleNamespace(id=user_id))

    def create_user_stub(self, id_: UUID, org_id: UUID, roles: set[str]) -> Any:
        """Create a user-like object for get_case_abac cached reads."""
        return OrgUser(
            id=id_,
            key="user@example.org",
            email="user@example.org",
            roles=roles,
            organization_id=org_id,
            is_active=True,
        )

    def create_update_user_cmd(
        self, user: Any, tgt_org_id: UUID, is_new_user: bool
    ) -> Any:
        """Create a command-like object for update_user_own_organization."""
        return SimpleNamespace(
            user=user, organization_id=tgt_org_id, is_new_user=is_new_user
        )

    # This lightweight data stub exposes only the behavior under test.
    # pylint: disable=too-few-public-methods
    class UserModelStub:
        """User model stub supporting model_copy used by update_user_own_organization."""

        def __init__(self, id_: UUID, org_id: UUID, roles: set[str]) -> None:
            self.id = id_
            self.organization_id = org_id
            self.roles = roles

        def model_copy(self) -> "BaseAbacTestCase.UserModelStub":
            """Return an independent copy of the user state."""

            return BaseAbacTestCase.UserModelStub(
                self.id, self.organization_id, set(self.roles)
            )

    # These test stubs model external policy objects rather than a full domain API.
    # pylint: disable=too-few-public-methods,too-many-instance-attributes
    class OrgPolicyDumpStub:
        """Organization policy stub exposing model_dump used to generate new user policies."""

        # The constructor mirrors the policy fields consumed by model_dump.
        # pylint: disable=too-many-arguments,too-many-positional-arguments
        def __init__(
            self,
            *,
            case_type_set_id: UUID,
            data_collection_id: UUID,
            read_col_set_id: UUID | None,
            write_col_set_id: UUID | None,
            add_case: bool,
            remove_case: bool,
            add_case_set: bool,
            remove_case_set: bool,
            read_case_set: bool,
            write_case_set: bool,
            is_private: bool = True,
            is_active: bool = True,
            from_data_collection_id: UUID | None = None,
        ) -> None:
            self.case_type_set_id = case_type_set_id
            self.data_collection_id = data_collection_id
            self.read_col_set_id = read_col_set_id
            self.write_col_set_id = write_col_set_id
            self.add_case = add_case
            self.remove_case = remove_case
            self.add_case_set = add_case_set
            self.remove_case_set = remove_case_set
            self.read_case_set = read_case_set
            self.write_case_set = write_case_set
            self.is_private = is_private
            self.is_active = is_active
            self.from_data_collection_id = from_data_collection_id

        # Keep the Pydantic-compatible signature; this stub does not filter fields.
        # pylint: disable=unused-argument
        def model_dump(self, exclude: set[str] | None = None) -> dict[str, Any]:
            """Return the stub's policy fields as a mapping."""

            return {
                "case_type_set_id": self.case_type_set_id,
                "data_collection_id": self.data_collection_id,
                "read_col_set_id": self.read_col_set_id,
                "write_col_set_id": self.write_col_set_id,
                "add_case": self.add_case,
                "remove_case": self.remove_case,
                "add_case_set": self.add_case_set,
                "remove_case_set": self.remove_case_set,
                "read_case_set": self.read_case_set,
                "write_case_set": self.write_case_set,
                "is_private": self.is_private,
                "is_active": self.is_active,
                "from_data_collection_id": self.from_data_collection_id,
            }


@pytest.mark.scenario_ids("TC-SEC-29-02", "TC-RBAC-05-02")
class TestRegisterHandlers(BaseAbacTestCase):
    def test_registers_ref_data_access_handler(self) -> None:
        """Register the reference-access command with its implementation."""
        self.service.register_handlers()

        self.app.register_handler.assert_any_call(
            command.RetrieveRefDataAccessCommand,
            self.service.retrieve_ref_data_access,
        )


class TestRegisterPolicies(BaseAbacTestCase):
    """Test registration of policies."""

    def test_retrieve_seq_distances_is_registered_for_case_abac(self) -> None:
        """Register sequence-distance retrieval as a Case ABAC command."""

        assert (
            command.RetrieveSeqDistancesByCasesCommand
            in BaseAbacService.CASE_ABAC_COMMANDS
        )

    def test_register_policies_registers_case_abac_commands(self) -> None:
        """register_policies registers CaseAbacPolicy for all CASE_ABAC_COMMANDS with DURING timing."""
        self.service.app.register_policy = Mock()  # type: ignore[method-assign]
        self.service.register_policies()
        calls = self.service.app.register_policy.call_args_list

        case_abac_calls = [
            call
            for call in calls
            if isinstance(call[0][1], CaseAbacPolicy)
            and call[0][2] == EventTiming.DURING
        ]

        assert len(case_abac_calls) == len(BaseAbacService.CASE_ABAC_COMMANDS)

        for call in case_abac_calls:
            args = call[0]
            assert args[0] is not None  # command_class
            assert args[1] is not None  # policy instance
            assert args[2] == EventTiming.DURING


@pytest.mark.scenario_ids("TC-SEC-29-02", "TC-RBAC-05-02")
class TestGetCaseAbac(BaseAbacTestCase):
    """Test get_case_abac behavior."""

    def test_get_case_abac_no_user_raises(self) -> None:
        """get_case_abac raises UnauthorizedAuthError when cmd.user is None."""
        cmd = SimpleNamespace(user=None)

        with pytest.raises(exc.UnauthorizedAuthError):
            _ = self.service.get_case_abac(cmd)

        self.repository.uow.assert_not_called()

    def test_get_case_abac_none_user_id_raises(self) -> None:
        """get_case_abac raises UnauthorizedAuthError when cmd.user.id is None."""
        cmd = self.create_cmd_with_user(None)

        with pytest.raises(exc.UnauthorizedAuthError):
            _ = self.service.get_case_abac(cmd)

        self.repository.uow.assert_not_called()

    def test_get_case_abac_full_access_short_circuits(self) -> None:
        """Full access users return is_full_access True and avoid repository calls."""
        cmd = self.create_cmd_with_user(self.user_id)

        user = self.create_user_stub(self.user_id, self.org_id, {"APP_ADMIN"})
        self.service._get_user_by_id_cached = Mock(return_value=user)

        abac = self.service.get_case_abac(cmd)
        assert abac.is_full_access
        assert abac.case_type_access_abacs == {}
        assert abac.case_type_share_abacs == {}
        self.service._get_user_by_id_cached.assert_called_once_with(self.user_id)
        self.repository.uow.assert_not_called()
        self.service.app.handle.assert_not_called()  # type: ignore[attr-defined]

    def test_get_case_abac_caches_results(self) -> None:
        """Repeated calls with same user id are memoized."""
        cmd = self.create_cmd_with_user(self.user_id)

        user = self.create_user_stub(self.user_id, self.org_id, {"APP_ADMIN"})
        self.service._get_user_by_id_cached = Mock(return_value=user)

        _ = self.service.get_case_abac(cmd)
        _ = self.service.get_case_abac(cmd)

        self.service._get_user_by_id_cached.assert_called_once_with(self.user_id)

    def test_get_case_abac_no_policies_returns_empty(self) -> None:
        """Non-admin user with no policies yields empty ABAC mappings."""
        cmd = self.create_cmd_with_user(self.user_id)

        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        self.service._get_user_by_id_cached = Mock(return_value=user)

        self.repository.crud.side_effect = [
            [],  # org access
            [],  # org share
            [],  # user access
            [],  # user share
        ]
        self.service.app.handle.side_effect = [  # type: ignore[attr-defined]
            [],  # ColCrudCommand
            [],  # CaseTypeSetMemberCrudCommand
            [],  # ColSetMemberCrudCommand
        ]

        abac = self.service.get_case_abac(cmd)

        assert not abac.is_full_access
        assert abac.case_type_access_abacs == {}
        assert abac.case_type_share_abacs == {}
        assert self.repository.crud.call_count == 4
        assert self.service.app.handle.call_count == 3  # type: ignore[attr-defined]

    def test_get_case_abac_with_policies_builds_intersection(self) -> None:
        """Intersection across org/user policies and ColSets is computed correctly."""

        cmd = self.create_cmd_with_user(self.user_id)

        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        self.service._get_user_by_id_cached = Mock(return_value=user)

        org_access = SimpleNamespace(
            case_type_set_id=self.case_type_set_id,
            data_collection_id=self.data_collection_id,
            read_col_set_id=self.read_col_set_id,
            write_col_set_id=self.write_col_set_id,
            add_case=True,
            remove_case=True,
            add_case_set=False,
            remove_case_set=True,
            read_case_set=True,
            write_case_set=False,
            is_private=True,
        )
        user_access = SimpleNamespace(
            case_type_set_id=self.case_type_set_id,
            data_collection_id=self.data_collection_id,
            read_col_set_id=self.read_col_set_id,
            write_col_set_id=self.write_col_set_id,
            add_case=True,
            remove_case=False,
            add_case_set=True,
            remove_case_set=True,
            read_case_set=True,
            write_case_set=True,
            is_private=True,
        )

        org_share = SimpleNamespace(
            case_type_set_id=self.case_type_set_id,
            data_collection_id=self.data_collection_id,
            from_data_collection_id=self.from_data_collection_id,
            add_case=True,
            remove_case=True,
            add_case_set=False,
            remove_case_set=False,
        )
        user_share = SimpleNamespace(
            case_type_set_id=self.case_type_set_id,
            data_collection_id=self.data_collection_id,
            from_data_collection_id=self.from_data_collection_id,
            add_case=True,
            remove_case=False,
            add_case_set=True,
            remove_case_set=False,
        )

        self.repository.crud.side_effect = [
            [org_access],  # OrganizationAccessCasePolicy READ_ALL
            [org_share],  # OrganizationShareCasePolicy READ_ALL
            [user_access],  # UserAccessCasePolicy READ_ALL
            [user_share],  # UserShareCasePolicy READ_ALL
        ]

        # app.handle calls: ColCrud, CaseTypeSetMemberCrud, ColSetMemberCrud
        self.service.app.handle.side_effect = [  # type: ignore[attr-defined]
            # ColCrudCommand -> produces mapping case_type_id -> {Col ids}
            [
                SimpleNamespace(id=self.col_id_1, case_type_id=self.case_type_id),
                SimpleNamespace(id=self.col_id_2, case_type_id=self.case_type_id),
                SimpleNamespace(id=self.col_id_3, case_type_id=self.case_type_id),
            ],
            # CaseTypeSetMemberCrudCommand -> map case_type_set_id -> {case_type_id}
            [
                SimpleNamespace(
                    case_type_set_id=self.case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
            ],
            # ColSetMemberCrudCommand -> memberships for read/write ColSets
            [
                SimpleNamespace(
                    col_set_id=self.read_col_set_id,
                    col_id=self.col_id_1,
                ),
                SimpleNamespace(
                    col_set_id=self.read_col_set_id,
                    col_id=self.col_id_2,
                ),
                SimpleNamespace(
                    col_set_id=self.write_col_set_id,
                    col_id=self.col_id_2,
                ),
                SimpleNamespace(
                    col_set_id=self.write_col_set_id,
                    col_id=self.col_id_3,
                ),
            ],
        ]

        abac = self.service.get_case_abac(cmd)

        assert not abac.is_full_access
        assert self.case_type_id in abac.case_type_access_abacs
        access_for_ct = abac.case_type_access_abacs[self.case_type_id]
        assert self.data_collection_id in access_for_ct
        access = access_for_ct[self.data_collection_id]
        assert access.add_case
        assert not access.remove_case  # AND of True and False -> False
        # read/write Col ids are intersection across Col map and set members AND across org/user dicts
        assert access.read_col_ids == {self.col_id_1, self.col_id_2}
        assert access.write_col_ids == {self.col_id_2, self.col_id_3}
        assert access.read_case_set
        assert not access.write_case_set
        # Share ABAC
        assert self.case_type_id in abac.case_type_share_abacs
        share_for_ct = abac.case_type_share_abacs[self.case_type_id]
        assert self.data_collection_id in share_for_ct
        share = share_for_ct[self.data_collection_id]
        assert share.add_case_from_data_collection_ids == {self.from_data_collection_id}
        assert share.remove_case_from_data_collection_ids == set()  # AND -> empty


@pytest.mark.scenario_ids("TC-SEC-29-02", "TC-RBAC-05-02")
class TestRetrieveRefDataAccess(BaseAbacTestCase):
    """Test reference-data access resolution."""

    def test_command_returns_access_for_its_user(self) -> None:
        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        expected = model.RefDataAccess(user_id=self.user_id, is_full_access=False)
        cmd = command.RetrieveRefDataAccessCommand(user=user)

        with patch.object(
            self.service, "_get_ref_data_access_cached", return_value=expected
        ) as cached_access:
            result = self.service.retrieve_ref_data_access(cmd)

        assert result is expected
        cached_access.assert_called_once_with(user)

    def create_access_policy(
        self,
        case_type_set_id: UUID,
        read_col_set_id: UUID | None,
        write_col_set_id: UUID | None,
    ) -> SimpleNamespace:
        """Build a minimal access policy with the supplied CaseType and ColSets."""

        return SimpleNamespace(
            case_type_set_id=case_type_set_id,
            data_collection_id=self.data_collection_id,
            is_private=False,
            add_case=False,
            remove_case=False,
            add_case_set=False,
            remove_case_set=False,
            read_col_set_id=read_col_set_id,
            write_col_set_id=write_col_set_id,
            read_case_set=False,
            write_case_set=False,
        )

    def create_share_policy(
        self,
        case_type_set_id: UUID,
        from_data_collection_id: UUID,
    ) -> SimpleNamespace:
        """Build a minimal share policy for one source data collection."""

        return SimpleNamespace(
            case_type_set_id=case_type_set_id,
            data_collection_id=self.data_collection_id,
            from_data_collection_id=from_data_collection_id,
            add_case=True,
            remove_case=False,
            add_case_set=False,
            remove_case_set=False,
        )

    # This policy matrix requires distinct IDs and collections to stay explicit.
    # pylint: disable=too-many-locals
    def test_policy_pair_case_type_scope_matches_and_unions_by_data_collection(
        self,
    ) -> None:
        """Union member intersections for matching collections, never cross-pair."""
        case_type_1, case_type_2, case_type_3, case_type_4 = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        org_case_type_set_1, org_case_type_set_2 = uuid4(), uuid4()
        user_case_type_set_1, user_case_type_set_2, user_case_type_set_3 = (
            uuid4(),
            uuid4(),
            uuid4(),
        )
        collection_1, collection_2, collection_3 = uuid4(), uuid4(), uuid4()
        organization_policies = cast(
            list[
                model.OrganizationAccessCasePolicy | model.OrganizationShareCasePolicy
            ],
            [
                SimpleNamespace(
                    case_type_set_id=org_case_type_set_1,
                    data_collection_id=collection_1,
                ),
                SimpleNamespace(
                    case_type_set_id=org_case_type_set_2,
                    data_collection_id=collection_2,
                ),
            ],
        )
        user_policies = cast(
            list[model.UserAccessCasePolicy | model.UserShareCasePolicy],
            [
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_1,
                    data_collection_id=collection_1,
                ),
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_2,
                    data_collection_id=collection_2,
                ),
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_3,
                    data_collection_id=collection_3,
                ),
            ],
        )
        case_type_set_member_map = {
            org_case_type_set_1: {case_type_1, case_type_2},
            org_case_type_set_2: {case_type_3},
            user_case_type_set_1: {case_type_2, case_type_3},
            user_case_type_set_2: {case_type_3, case_type_4},
            user_case_type_set_3: {case_type_1},
        }

        case_type_ids = AbacService._get_policy_pair_case_type_ids(
            organization_policies,
            user_policies,
            case_type_set_member_map,
        )

        assert case_type_ids == {case_type_2, case_type_3}

    # This policy matrix requires distinct IDs and collections to stay explicit.
    # pylint: disable=too-many-locals
    def test_access_policy_intersections_union_col_ids_by_data_collection(
        self,
    ) -> None:
        """Only pairwise CaseType and ColSet member intersections grant columns."""
        case_type_1, case_type_2, case_type_3, case_type_4 = (
            uuid4(),
            uuid4(),
            uuid4(),
            uuid4(),
        )
        org_case_type_set_1, org_case_type_set_2 = uuid4(), uuid4()
        user_case_type_set_1, user_case_type_set_2, user_case_type_set_3 = (
            uuid4(),
            uuid4(),
            uuid4(),
        )
        org_col_set_1, org_col_set_2 = uuid4(), uuid4()
        user_col_set_1, user_col_set_2, user_col_set_3 = uuid4(), uuid4(), uuid4()
        collection_1, collection_2, collection_3 = uuid4(), uuid4(), uuid4()
        org_access_policies = [
            self.create_access_policy(org_case_type_set_1, org_col_set_1, None),
            self.create_access_policy(org_case_type_set_2, org_col_set_2, None),
        ]
        user_access_policies = [
            self.create_access_policy(user_case_type_set_1, user_col_set_1, None),
            self.create_access_policy(user_case_type_set_2, user_col_set_2, None),
            self.create_access_policy(user_case_type_set_3, user_col_set_3, None),
        ]
        org_access_policies[0].data_collection_id = collection_1
        org_access_policies[1].data_collection_id = collection_2
        user_access_policies[0].data_collection_id = collection_1
        user_access_policies[1].data_collection_id = collection_2
        user_access_policies[2].data_collection_id = collection_3
        case_type_set_member_map = {
            org_case_type_set_1: {case_type_1, case_type_2},
            org_case_type_set_2: {case_type_3},
            user_case_type_set_1: {case_type_2, case_type_3},
            user_case_type_set_2: {case_type_3, case_type_4},
            user_case_type_set_3: {case_type_1},
        }
        col_map = {
            case_type_1: {self.col_id_1},
            case_type_2: {self.col_id_2},
            case_type_3: {self.col_id_3},
            case_type_4: {self.col_id_3},
        }
        col_set_member_map = {
            org_col_set_1: {self.col_id_1, self.col_id_2},
            user_col_set_1: {self.col_id_2, self.col_id_3},
            org_col_set_2: {self.col_id_3},
            user_col_set_2: {self.col_id_3},
            user_col_set_3: {self.col_id_1, self.col_id_3},
        }

        access_abacs = AbacService._get_access_intersect(
            cast(
                list[model.OrganizationAccessCasePolicy],
                org_access_policies,
            ),
            cast(list[model.UserAccessCasePolicy], user_access_policies),
            case_type_set_member_map,
            col_map,
            col_set_member_map,
        )

        assert access_abacs[case_type_2][collection_1].read_col_ids == {self.col_id_2}
        assert access_abacs[case_type_3][collection_2].read_col_ids == {self.col_id_3}
        assert {
            case_type_id
            for case_type_id, collection_access in access_abacs.items()
            if collection_access
        } == {case_type_2, case_type_3}

    def test_resolves_allowed_ref_dims_with_repository_read_fields(self) -> None:
        """Read reference-dimension IDs for the already-filtered reference columns."""
        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        self.service.role_set_map.update(
            {
                CommonRoleSet.GE_REFDATA_ADMIN: set(),  # type: ignore[dict-item]
                CommonRoleSet.GE_ORG_ADMIN: set(),  # type: ignore[dict-item]
            }
        )
        self.repository.crud.side_effect = [
            [],  # OrganizationAccessCasePolicy READ_ALL
            [],  # OrganizationShareCasePolicy READ_ALL
            [],  # UserAccessCasePolicy READ_ALL
            [],  # UserShareCasePolicy READ_ALL
        ]
        self.case_repository.read_fields.return_value = []
        self.service.app.handle.side_effect = [  # type: ignore[attr-defined]
            [],  # CaseTypeSetMemberCrudCommand for policy sets
            [],  # ColCrudCommand for candidate CaseTypes
            [],  # ColSetMemberCrudCommand for policy sets and candidate Cols
            [],  # CaseTypeSetMemberCrudCommand for final visible CaseTypes
        ]

        access = self.service.retrieve_ref_data_access(
            cast(command.Command, SimpleNamespace(user=user))
        )

        assert access.dim_ids == set()
        assert access.ref_dim_ids == set()
        assert access.case_type_ids == set()
        assert access.case_type_set_ids == set()
        assert access.col_ids == set()
        assert access.col_set_ids == set()
        assert self.service.app.handle.call_count == 4  # type: ignore[attr-defined]
        col_command = self.service.app.handle.call_args_list[1][0][0]  # type: ignore[attr-defined]
        assert isinstance(col_command, command.ColCrudCommand)
        assert col_command.user is None
        member_command = self.service.app.handle.call_args_list[2][0][0]  # type: ignore[attr-defined]
        assert isinstance(member_command, command.ColSetMemberCrudCommand)
        visible_case_type_command = self.service.app.handle.call_args_list[3][0][0]  # type: ignore[attr-defined]
        assert isinstance(
            visible_case_type_command, command.CaseTypeSetMemberCrudCommand
        )
        read_fields_call = self.case_repository.read_fields.call_args
        assert read_fields_call.args[1] == self.user_id
        assert read_fields_call.args[2] is model.RefCol
        assert read_fields_call.args[3] == ["ref_dim_id"]
        assert isinstance(read_fields_call.kwargs["filter"], UuidSetFilter)
        assert read_fields_call.kwargs["filter"].key == "id"
        assert read_fields_call.kwargs["filter"].members == frozenset()

    # The test constructs and verifies the full policy-to-scope pipeline.
    # pylint: disable=too-many-locals,too-many-statements
    def test_intersects_org_user_policies_and_derives_scope_sets(self) -> None:
        """Matched target-collection policy pairs contribute the final scope."""
        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        self.service.role_set_map.update(
            {
                CommonRoleSet.GE_REFDATA_ADMIN: set(),  # type: ignore[dict-item]
                CommonRoleSet.GE_ORG_ADMIN: set(),  # type: ignore[dict-item]
            }
        )
        other_case_type_id = uuid4()
        hidden_case_type_id = uuid4()
        org_case_type_set_id = self.case_type_set_id
        user_case_type_set_id = uuid4()
        org_share_case_type_set_id = uuid4()
        user_share_case_type_set_id = uuid4()
        mismatched_org_share_case_type_set_id = uuid4()
        mismatched_user_share_case_type_set_id = uuid4()
        unreferenced_case_type_set_id = uuid4()
        other_col_set_id = uuid4()
        hidden_col_set_id = uuid4()
        org_read_col_set_id = self.read_col_set_id
        user_read_col_set_id = uuid4()
        org_write_col_set_id = self.write_col_set_id
        user_write_col_set_id = uuid4()

        org_access_policy = self.create_access_policy(
            org_case_type_set_id, org_read_col_set_id, org_write_col_set_id
        )
        user_access_policy = self.create_access_policy(
            user_case_type_set_id, user_read_col_set_id, user_write_col_set_id
        )
        org_share_policy = self.create_share_policy(
            org_share_case_type_set_id, self.from_data_collection_id
        )
        user_share_policy = self.create_share_policy(
            user_share_case_type_set_id, self.from_data_collection_id
        )
        mismatched_org_share_policy = self.create_share_policy(
            mismatched_org_share_case_type_set_id, self.from_data_collection_id
        )
        mismatched_user_share_policy = self.create_share_policy(
            mismatched_user_share_case_type_set_id, self.new_org_id
        )
        self.repository.crud.side_effect = [
            [org_access_policy],
            [org_share_policy, mismatched_org_share_policy],
            [user_access_policy],
            [user_share_policy, mismatched_user_share_policy],
        ]
        ref_dim_id = uuid4()
        self.case_repository.read_fields.return_value = [(ref_dim_id,)]
        col_id_4 = uuid4()
        dim_id_2 = uuid4()
        ref_col_id_2 = uuid4()
        self.service.app.handle.side_effect = [  # type: ignore[attr-defined]
            [
                SimpleNamespace(
                    case_type_set_id=org_case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=org_case_type_set_id,
                    case_type_id=other_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_id,
                    case_type_id=hidden_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=org_share_case_type_set_id,
                    case_type_id=other_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=user_share_case_type_set_id,
                    case_type_id=other_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=mismatched_org_share_case_type_set_id,
                    case_type_id=hidden_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=mismatched_user_share_case_type_set_id,
                    case_type_id=hidden_case_type_id,
                ),
            ],
            [
                SimpleNamespace(
                    id=self.col_id_1,
                    case_type_id=self.case_type_id,
                    dim_id=self.case_type_id,
                    ref_col_id=self.col_id_1,
                ),
                SimpleNamespace(
                    id=self.col_id_2,
                    case_type_id=self.case_type_id,
                    dim_id=self.case_type_id,
                    ref_col_id=self.col_id_2,
                ),
                SimpleNamespace(
                    id=self.col_id_3,
                    case_type_id=self.case_type_id,
                    dim_id=self.case_type_id,
                    ref_col_id=self.col_id_3,
                ),
                SimpleNamespace(
                    id=col_id_4,
                    case_type_id=other_case_type_id,
                    dim_id=dim_id_2,
                    ref_col_id=ref_col_id_2,
                ),
            ],
            [
                SimpleNamespace(col_set_id=org_read_col_set_id, col_id=self.col_id_1),
                SimpleNamespace(col_set_id=org_read_col_set_id, col_id=self.col_id_2),
                SimpleNamespace(col_set_id=user_read_col_set_id, col_id=self.col_id_2),
                SimpleNamespace(col_set_id=user_read_col_set_id, col_id=self.col_id_3),
                SimpleNamespace(col_set_id=org_write_col_set_id, col_id=self.col_id_1),
                SimpleNamespace(col_set_id=user_write_col_set_id, col_id=self.col_id_1),
                SimpleNamespace(col_set_id=user_write_col_set_id, col_id=self.col_id_3),
                SimpleNamespace(col_set_id=other_col_set_id, col_id=self.col_id_1),
                SimpleNamespace(col_set_id=hidden_col_set_id, col_id=self.col_id_3),
                SimpleNamespace(col_set_id=org_share_case_type_set_id, col_id=col_id_4),
            ],
            [
                SimpleNamespace(
                    case_type_set_id=org_case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=user_case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=unreferenced_case_type_set_id,
                    case_type_id=self.case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=org_share_case_type_set_id,
                    case_type_id=other_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=user_share_case_type_set_id,
                    case_type_id=other_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=mismatched_org_share_case_type_set_id,
                    case_type_id=hidden_case_type_id,
                ),
                SimpleNamespace(
                    case_type_set_id=mismatched_user_share_case_type_set_id,
                    case_type_id=hidden_case_type_id,
                ),
            ],
        ]

        access = self.service.retrieve_ref_data_access(
            cast(command.Command, SimpleNamespace(user=user))
        )

        assert access.case_type_ids == {
            self.case_type_id,
            other_case_type_id,
            hidden_case_type_id,
        }
        assert access.case_type_set_ids == {
            org_case_type_set_id,
            user_case_type_set_id,
            unreferenced_case_type_set_id,
            org_share_case_type_set_id,
            user_share_case_type_set_id,
            mismatched_org_share_case_type_set_id,
            mismatched_user_share_case_type_set_id,
        }
        assert access.col_ids == {self.col_id_1, self.col_id_2}
        assert access.col_set_ids == {
            org_read_col_set_id,
            user_read_col_set_id,
            org_write_col_set_id,
            user_write_col_set_id,
            other_col_set_id,
        }
        assert access.dim_ids == {self.case_type_id}
        assert access.ref_col_ids == {self.col_id_1, self.col_id_2}
        assert access.ref_dim_ids == {ref_dim_id}
        visible_col_command = self.service.app.handle.call_args_list[1][0][0]  # type: ignore[attr-defined]
        assert isinstance(visible_col_command, command.ColCrudCommand)
        assert isinstance(visible_col_command.query_filter, UuidSetFilter)
        assert visible_col_command.query_filter.key == "case_type_id"
        membership_command = self.service.app.handle.call_args_list[2][0][0]  # type: ignore[attr-defined]
        assert isinstance(membership_command, command.ColSetMemberCrudCommand)
        assert isinstance(membership_command.query_filter, CompositeFilter)
        assert membership_command.query_filter.operator.value == "OR"
        assert membership_command.user is user
        assert self.service.app.handle.call_count == 4  # type: ignore[attr-defined]
        read_fields_call = self.case_repository.read_fields.call_args
        assert isinstance(read_fields_call.kwargs["filter"], UuidSetFilter)
        assert read_fields_call.kwargs["filter"].members == frozenset(
            {self.col_id_1, self.col_id_2}
        )


@pytest.mark.scenario_ids("TC-SEC-29-02", "TC-RBAC-05-02")
class TestTempUpdateUserOrganization(BaseAbacTestCase):
    """Test update_user_own_organization behavior."""

    def test_no_change_same_org_returns_early(self) -> None:
        """When target org is same and not new user, returns early without side effects."""
        self.app.get_feature_flag = Mock(return_value=True)  # type: ignore[method-assign]
        user = self.UserModelStub(self.user_id, self.org_id, {"ORG_USER"})
        cmd = self.create_update_user_cmd(user, self.org_id, is_new_user=False)
        with (
            patch.object(
                AbacService, "_GET_USER_BY_ID_CACHE", new=MagicMock()
            ) as user_cache,
            patch.object(
                AbacService, "_GET_CASE_ABAC_CACHE", new=MagicMock()
            ) as case_abac_cache,
        ):
            retval = self.service.update_user_own_organization(cmd)

        assert retval is user
        self.repository.uow.assert_not_called()
        self.service.app.handle.assert_not_called()  # type: ignore[attr-defined]
        user_cache.clear.assert_not_called()
        case_abac_cache.clear.assert_not_called()

    def test_happy_path_transfers_policies_and_updates_user(self) -> None:
        """Transfers policies to new org, deletes old user policies, creates new, updates user, and clears caches."""
        self.app.get_feature_flag = Mock(return_value=True)  # type: ignore[method-assign]
        user = self.create_user_stub(self.user_id, self.org_id, {"ORG_USER"})
        cmd = self.create_update_user_cmd(user, self.new_org_id, is_new_user=False)

        existing_uap_id = uuid4()
        existing_usp_id = uuid4()
        existing_user_access_policies = [SimpleNamespace(id=existing_uap_id)]
        existing_user_share_policies = [SimpleNamespace(id=existing_usp_id)]

        org_access_policies = [
            self.OrgPolicyDumpStub(
                case_type_set_id=self.case_type_set_id,
                data_collection_id=self.data_collection_id,
                read_col_set_id=self.read_col_set_id,
                write_col_set_id=self.write_col_set_id,
                add_case=True,
                remove_case=False,
                add_case_set=True,
                remove_case_set=False,
                read_case_set=True,
                write_case_set=False,
                is_private=True,
            )
        ]
        org_share_policies = [
            self.OrgPolicyDumpStub(
                case_type_set_id=self.case_type_set_id,
                data_collection_id=self.data_collection_id,
                read_col_set_id=None,
                write_col_set_id=None,
                add_case=True,
                remove_case=False,
                add_case_set=False,
                remove_case_set=False,
                read_case_set=False,
                write_case_set=False,
                is_private=True,
                from_data_collection_id=self.from_data_collection_id,
            )
        ]

        self.service.app.handle.side_effect = [  # type: ignore[attr-defined]
            existing_user_access_policies,
            existing_user_share_policies,
            org_access_policies,
            org_share_policies,
            None,  # delete user access
            None,  # delete user share
            [SimpleNamespace()],  # created user access policies
            [SimpleNamespace()],  # created user share policies
            OrgUser(  # updated user (real model)
                id=self.user_id,
                key="user@example.org",
                email="user@example.org",
                roles={"ORG_USER"},
                organization_id=self.new_org_id,
                is_active=True,
            ),
        ]

        with (
            patch.object(
                AbacService._get_user_by_id_cached, "cache_clear"
            ) as user_cache_clear,
            patch.object(
                AbacService._get_case_abac_cached, "cache_clear"
            ) as case_abac_cache_clear,
            patch.object(
                AbacService._get_ref_data_access_cached, "cache_clear"
            ) as ref_data_access_cache_clear,
        ):
            updated_user = self.service.update_user_own_organization(cmd)
            self.service._invalidate_cache(cmd)

        assert updated_user.organization_id == self.new_org_id
        assert self.service.app.handle.call_count == 9  # type: ignore[attr-defined]
        delete_uap_call = self.service.app.handle.call_args_list[4][0][0]  # type: ignore[attr-defined]
        delete_usp_call = self.service.app.handle.call_args_list[5][0][0]  # type: ignore[attr-defined]
        assert delete_uap_call is not None
        assert delete_usp_call is not None
        user_cache_clear.assert_called_once()
        case_abac_cache_clear.assert_called_once()
        ref_data_access_cache_clear.assert_called_once()
