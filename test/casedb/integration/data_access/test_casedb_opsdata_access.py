import logging
from collections.abc import Callable
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from rich import print as rich_print

from gen_epix.casedb.domain import enum, exc, model
from gen_epix.casedb.domain.command import CaseCrudCommand
from gen_epix.casedb.domain.command.case import (
    CaseSetCrudCommand,
    CaseSetMemberCrudCommand,
    CreateCaseSetCommand,
    RetrieveCaseRightsCommand,
    RetrieveCasesByIdCommand,
)
from gen_epix.commondb.domain.enum import AppType
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.fastapp import CrudOperation
from gen_epix.filter import UuidSetFilter
from gen_epix.seqdb.domain import enum as seqdb_enum
from test.casedb.casedb_test_client import CasedbTestClient as Env
from test.casedb.integration.data_access.base_opsdata import (
    DEV_REPOSITORY_CONFIG,
    SKIP_ENDPOINTS,
    TEST_TYPE,
    VERBOSE,
)
from test.casedb.integration.data_access.setup.define_edge_cases_operational import (
    DATA_COLLECTIONS_OP,
    EDGE_CASES_OP,
    EDGE_CASES_OP_BY_USER,
    EdgeCaseSpecOp,
)
from test.casedb.integration.data_access.setup.define_edge_cases_reference import (
    EdgeCaseSpec,
)

SEQDB_APP_CFGS = get_app_cfgs(
    AppType.SEQDB,
    seqdb_enum.ServiceType,
    seqdb_enum.RepositoryType,
    TEST_TYPE,
    log_any=VERBOSE,
)
CASEDB_APP_CFGS = get_app_cfgs(
    AppType.CASEDB,
    enum.ServiceType,
    enum.RepositoryType,
    TEST_TYPE,
    seqdb_app_cfgs=SEQDB_APP_CFGS,
    log_any=VERBOSE,
)


def _assert_access(expected_access: bool, action: Callable[[], Any]) -> Any:
    if expected_access:
        return action()
    with pytest.raises(exc.UnauthorizedAuthError):
        action()
    return None


def _create_operational_case_set(
    env: Env,
    user: model.User,
    case: model.Case,
    code: str,
    case_ids: set[UUID],
) -> model.CaseSet:
    assert case.id is not None
    case_set_category = env.get_obj(
        model.CaseSetCategory, "operational_case_set_category"
    )
    case_set_status = env.get_obj(model.CaseSetStatus, "operational_case_set_status")
    assert isinstance(case_set_category, model.CaseSetCategory)
    assert isinstance(case_set_status, model.CaseSetStatus)
    assert case_set_category.id is not None
    assert case_set_status.id is not None

    data_collection_names = [
        f"data_collection{data_collection_code.removeprefix('dc')}"
        for data_collection_code, case_codes in DATA_COLLECTIONS_OP.items()
        if case.code in case_codes
    ]
    assert data_collection_names
    data_collection_ids: list[UUID] = []
    for data_collection_name in data_collection_names:
        data_collection = env.get_obj(model.DataCollection, data_collection_name)
        assert isinstance(data_collection, model.DataCollection)
        assert data_collection.id is not None
        data_collection_ids.append(data_collection.id)

    case_set = env.app.handle(
        CreateCaseSetCommand(
            user=user,
            case_set=model.CaseSet(
                case_type_id=case.case_type_id,
                created_in_data_collection_id=data_collection_ids[0],
                case_set_category_id=case_set_category.id,
                case_set_status_id=case_set_status.id,
                name=code,
                code=code,
                description=f"Operational access test for {case.code}",
            ),
            data_collection_ids=set(data_collection_ids),
            case_ids=case_ids,
        )
    )
    assert isinstance(case_set, model.CaseSet)
    return case_set


@pytest.fixture(scope="module", name="env")
def get_test_client() -> Env:
    """
    Get a test client for casedb integration tests.

    This fixture initializes a test client with the appropriate configuration for casedb integration tests.
    It uses the DEV_REPOSITORY_CONFIG specified in the base_empty.py file,
    which is set to use an empty dictionary repository for testing edge cases with no data.
    """
    return Env.get_test_client(  # type: ignore[return-value]
        test_type=TEST_TYPE.value,
        app_cfg=CASEDB_APP_CFGS[f"{TEST_TYPE.value}__{DEV_REPOSITORY_CONFIG.value}"],
        verbose=VERBOSE,
        log_level=logging.ERROR,
        use_endpoints=not SKIP_ENDPOINTS,
    )


@pytest.fixture(scope="module")
def setup_case_sets_operational(
    env: Env,
    setup_case_data_operational: None,
) -> dict[str, tuple[model.Case, model.CaseSet]]:
    """Create one case set and member for each operational edge-case Case."""
    root_user = env.get_root_user()
    case_set_category = env.create_case_set_category(
        root_user, "operational_case_set_category"
    )
    case_set_status = env.create_case_set_status(
        root_user, "operational_case_set_status"
    )
    cases: list[model.Case] = env.app.handle(
        CaseCrudCommand(user=root_user, operation=CrudOperation.READ_ALL)
    )
    operational_case_codes = {
        case_code
        for case_codes in DATA_COLLECTIONS_OP.values()
        for case_code in case_codes
    }

    case_sets_by_code: dict[str, tuple[model.Case, model.CaseSet]] = {}
    for case in cases:
        if case.code not in operational_case_codes:
            continue
        assert case.id is not None
        data_collection_names = [
            f"data_collection{data_collection_code.removeprefix('dc')}"
            for data_collection_code, case_codes in DATA_COLLECTIONS_OP.items()
            if case.code in case_codes
        ]
        assert data_collection_names
        data_collection_ids = []
        for data_collection_name in data_collection_names:
            data_collection = env.get_obj(model.DataCollection, data_collection_name)
            assert data_collection.id is not None
            data_collection_ids.append(data_collection.id)

        case_set = env.app.handle(
            CreateCaseSetCommand(
                user=root_user,
                case_set=model.CaseSet(
                    case_type_id=case.case_type_id,
                    created_in_data_collection_id=data_collection_ids[0],
                    case_set_category_id=case_set_category.id,
                    case_set_status_id=case_set_status.id,
                    name=f"set_{case.code}",
                    code=case.code,
                    description=f"Operational access test for {case.code}",
                ),
                data_collection_ids=set(data_collection_ids[1:]),
                case_ids={case.id},
            )
        )
        assert isinstance(case_set, model.CaseSet)
        case_sets_by_code[case.code] = (case, case_set)

    return case_sets_by_code


@pytest.mark.scenario_ids(
    "TC-RBAC-04-07",
    "TC-RBAC-04-01",
    "TC-BIO-04-01",
    "TC-BIO-04-01",
    "TC-RBAC-02-02",
    "TC-RBAC-02-04",
    "TC-RBAC-05-01",
)
@pytest.mark.integration
class TestCasedbEdgeCasesAccess:
    """
    Integration tests for edge cases in case access control within the CASEDB service.

    Covers ABAC/RBAC boundary conditions, cross-organization access, and permission escalation attempts.
    """

    @pytest.fixture(autouse=True)
    def setup(self, env: Env) -> None:
        """Auto-inject the env fixture into the class."""
        self.env = env

        # if VERBOSE:
        #     rich_print(self.env.db[model.DataCollection])

    def get_user(self, user_name: str) -> model.User:
        """Helper method to retrieve a user by name from the test client environment."""
        return self.env.get_obj(model.User, user_name)  # type: ignore[return-value]

    # -------------------------------------------------------------------------
    # Read access edge cases
    # -------------------------------------------------------------------------
    def test_org_user_1_exists(
        self, setup_test_users_and_organizations_operational: None
    ) -> None:
        """
        Test to verify org user 1 exists and can be retrieved.
        """

        # This test is just to verify that the org user created in the setup can be retrieved successfully.
        # It's a sanity check to ensure that the user setup is correct before we run access tests.
        org_user = self.get_user("org_user1_1")

        assert org_user is not None
        assert org_user.name == "org_user1_1"
        print(f"Retrieved user: {org_user.id} with name: {org_user.name}")

    # @pytest.mark.skip(reason="Interferes wit other tests")
    def test_root_user_can_create_case(self, setup_case_data_operational: None) -> None:
        """
        Test that a root user can create a case and that the created case is retrievable.

        This verifies that root users have the necessary permissions to create and access cases.
        """
        root_user = self.env.get_root_user()

        # case_type1 and data_collection1 are created in the setup_case_data_reference fixture

        # created_at = datetime(2025, 1, 1, tzinfo=UTC)
        # modified_at = datetime(2025, 6, 1, tzinfo=UTC)

        # Override modified_by to be a different user to verify that the value set by the test client
        # is not being overridden by the policy,
        # since root user should bypass the policy and keep the values provided in the command.
        modified_by = self.get_user("org_user1_1").id

        case_result = self.env.create_case(
            root_user,
            code="case1_99",  # Do not use a code that is already used by other test cases created in the setup.
            data_collections_or_str="data_collection9",
            # created_at=created_at,
            # modified_at=modified_at,
            # modified_by=modified_by,
        )

        assert isinstance(case_result, model.Case)

        print(f"Created case with id: {case_result.id}")

        # Now verift that the created case has created_at, modified_at, and modified_by fields set by the SetModelProcessMetadataPolicy,
        # which should be the case since root user should bypass the policy and keep the values provided in the command,
        # which are set to fixed values in the test client for testing purposes.
        # assert (
        #     case_result.created_at == created_at
        # ), "created_at should be set to the fixed value provided in the command for root user"
        # assert (
        #     case_result.modified_at == modified_at
        # ), "modified_at should be set to the fixed value provided in the command for root user"
        # assert (
        #     case_result.modified_by == modified_by
        # ), "modified_by should be set to the user specified in the command for root user"

    # testing capabilities of the test client for the edge cases related to access to operational data
    def test_root_user_can_create_case_in_2_data_collections(
        self, setup_case_data_operational: None
    ) -> None:
        """
        Test that a root user can create a case that belongs to 2 data collections and that the created case is retrievable.

        This verifies that root users have the necessary permissions to create and access cases that belong to multiple data collections.
        """
        root_user = self.env.get_root_user()

        # case_type1, data_collection1 and data_collection2 are created in the setup_case_data_reference fixture

        case_result = self.env.create_case(
            root_user,
            code="case1_100",  # Do not use a code that is already used by other test cases created in the setup.
            data_collections_or_str=["data_collection9", "data_collection10"],
        )

        assert isinstance(case_result, model.Case)

        print(f"Created case with id: {case_result.id} belonging to 2 data collections")

    # -------------------------------------------------------------------------
    # TODO LSP-2883: Remove these comments when happy with the test coverage and confidence in the test client for testing access to operational data edge cases.
    # (because now we set up expectation through the setup/define_edge_cases_operational.py file
    # case.content is json, only cols that you have access through ABAC policy
    # 1.
    # retrieve complete case type for case type of the case
    # this will give the case_type_access_abacs for each data collection
    #         read_col_ids: set[UUID] = Field(
    #     description="The IDs of the columns for which values can be read, limited to the CaseType and data collection"
    # )
    #  --> What can be read for each data collection

    # 2. for each case retrieve which data collection it belongs to through the created_in_data_collection_id field and the
    # case data collection links table (koppeltabel)
    #  -> Data collections
    # 3. compare 1. and 2. for read access on case.content (dict with col_id as key and col_value as value)
    # --------------------------------------------------------------------------
    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES_OP,
        ids=[x.user_name for x in EDGE_CASES_OP],
    )
    # Note: replace setup_case_data_reference with new setup for operational data later
    def test_case_and_content_cols_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_operational: None
    ) -> None:
        user = self.get_user(spec.user_name)

        # TODO LSP-2883: Do sanity check on some of the edge cases to validate expectations
        if VERBOSE:
            rich_print(EDGE_CASES_OP_BY_USER[spec.user_name])
            # rich_print(self.env.db[model.Case])
            # self.env.print_user_access_case_policies()
            # self.env.print_cases()

        root_user = self.env.get_root_user()

        # Now retrieve cases for the user and print them out to manually verify that the access matches the expected access declared in EdgeCaseSpec.expected_cases,
        # which is based on the intersection of org-level and user-level policies for operational data access.
        get_cmd = CaseCrudCommand(user=root_user, operation=CrudOperation.READ_ALL)
        full_cases: list[model.Case] = self.env.app.handle(get_cmd)

        all_cases = []

        # per case in full_cases, create a command
        for case in full_cases:
            # User has to retrieve cases per case type
            get_cmd_user = RetrieveCasesByIdCommand(
                case_type_id=case.case_type_id,  # CaseType is required for access control checks
                case_ids=[case.id],
                user=user,
            )

            # If case is in expected cases, we set is_allowed to True, otherwise False.
            is_allowed = case.code in spec.expected_cases

            case_objs = None
            try:
                if is_allowed:
                    case_objs = self.env.app.handle(get_cmd_user)
                else:
                    with pytest.raises(exc.UnauthorizedAuthError):
                        case_objs = self.env.app.handle(get_cmd_user)
            except Exception as e:
                if is_allowed:
                    msg = f"Command for case with code {case.code} of case type {case.case_type_id} for user '{spec.user_name}' (allowed={is_allowed}) raised exception: {e}"
                else:
                    msg = f"Command for case with code {case.code} of case type {case.case_type_id} for user '{spec.user_name}' (allowed={is_allowed}) did not raise (correct) exception: {e}"
                if VERBOSE:
                    print(f"\t{msg}")
                raise AssertionError(msg)

            if case_objs is not None:
                all_cases.extend(case_objs)

        actual = (
            {case.code for case in all_cases} if isinstance(all_cases, list) else set()
        )

        if VERBOSE:
            rich_print(
                f"\nUser '{spec.user_name}' has access to cases: {sorted(actual)}"
            )

        assert actual == set(spec.expected_cases.keys()), (
            f"\n{spec.description}"
            f"\n  Expected access to cases: {sorted(spec.expected_cases.keys())}"
            f"\n  Actual access: {sorted(actual) if actual else '\u2205'}"
        )

        # For each accessible case, verify case.content contains exactly the expected cols.
        case_by_code = {case.code: case for case in all_cases}
        for case_code, expected_col_codes in spec.expected_cases.items():
            case_obj = case_by_code[case_code]
            actual_col_ids = set(case_obj.content.keys())
            expected_col_ids = {
                self.env.get_obj(model.Col, col_code).id  # type: ignore[union-attr]
                for col_code in expected_col_codes
            }
            if actual_col_ids == expected_col_ids:
                continue

            # Repository/service cascade reads were removed; in that mode content can be
            # intentionally omitted from retrieved Case payloads. Validate effective
            # read rights for the same case as an equivalent access check.
            if actual_col_ids:
                assert actual_col_ids == expected_col_ids, (
                    f"\n{spec.description}"
                    f"\n  Case '{case_code}': content col mismatch"
                    f"\n  Expected cols: {sorted(expected_col_codes)}"
                    f"\n  Actual col ids: {sorted(str(c) for c in actual_col_ids)}"
                )

            assert case_obj.id is not None
            case_rights = self.env.app.handle(
                RetrieveCaseRightsCommand(
                    user=user,
                    case_type_id=case_obj.case_type_id,
                    case_ids=[case_obj.id],
                )
            )
            assert len(case_rights) == 1
            rights_col_ids = set(case_rights[0].read_col_ids)
            assert rights_col_ids == expected_col_ids, (
                f"\n{spec.description}"
                f"\n  Case '{case_code}': read rights col mismatch"
                f"\n  Expected cols: {sorted(expected_col_codes)}"
                f"\n  Actual right col ids: {sorted(str(c) for c in rights_col_ids)}"
            )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES_OP,
        ids=[x.user_name for x in EDGE_CASES_OP],
    )
    def test_case_sets_and_members_access_matches_expected(
        self,
        spec: EdgeCaseSpec,
        setup_case_sets_operational: dict[str, tuple[model.Case, model.CaseSet]],
    ) -> None:
        user = self.get_user(spec.user_name)
        case_sets_by_code = setup_case_sets_operational
        case_set_ids = {
            case_set.id
            for _, case_set in case_sets_by_code.values()
            if case_set.id is not None
        }

        accessible_case_sets: list[model.CaseSet] = self.env.app.handle(
            CaseSetCrudCommand(
                user=user,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(key="id", members=frozenset(case_set_ids)),
            )
        )
        actual_case_set_codes = {case_set.code for case_set in accessible_case_sets}
        expected_case_codes = set(spec.expected_cases)
        assert actual_case_set_codes == expected_case_codes, (
            f"\n{spec.description}"
            f"\n  Expected accessible CaseSets: {sorted(expected_case_codes)}"
            f"\n  Actual accessible CaseSets: {sorted(actual_case_set_codes)}"
        )

        accessible_members: list[model.CaseSetMember] = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=user,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="case_set_id", members=frozenset(case_set_ids)
                ),
            )
        )
        actual_member_pairs = {
            (member.case_id, member.case_set_id) for member in accessible_members
        }
        expected_member_pairs = {
            (case.id, case_set.id)
            for case_code in expected_case_codes
            for case, case_set in [case_sets_by_code[case_code]]
            if case.id is not None and case_set.id is not None
        }
        assert actual_member_pairs == expected_member_pairs, (
            f"\n{spec.description}"
            f"\n  Expected accessible CaseSetMembers: {expected_member_pairs}"
            f"\n  Actual accessible CaseSetMembers: {actual_member_pairs}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES_OP,
        ids=[x.user_name for x in EDGE_CASES_OP],
    )
    def test_case_set_and_member_crud_operations_match_expected(
        self,
        spec: EdgeCaseSpecOp,
        setup_case_sets_operational: dict[str, tuple[model.Case, model.CaseSet]],
    ) -> None:
        user = self.get_user(spec.user_name)
        root_user = self.env.get_root_user()
        case_sets_by_code = setup_case_sets_operational
        expected_case_codes = set(spec.expected_cases)
        existing_case_codes = list(case_sets_by_code)
        case_set_ids: dict[str, UUID] = {}
        for case_code, (_, case_set) in case_sets_by_code.items():
            assert case_set.id is not None
            case_set_ids[case_code] = case_set.id
        existing_case_set_ids = [case_set_ids[code] for code in existing_case_codes]
        root_members: list[model.CaseSetMember] = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
                query_filter=UuidSetFilter(
                    key="case_set_id", members=frozenset(existing_case_set_ids)
                ),
            )
        )
        members_by_case_set_id = {member.case_set_id: member for member in root_members}
        member_ids_by_case_code: dict[str, UUID] = {}
        for case_code in existing_case_codes:
            member = members_by_case_set_id.get(case_set_ids[case_code])
            if member is not None:
                assert member.id is not None
                member_ids_by_case_code[case_code] = member.id

        target_case_code = next(iter(expected_case_codes), "case5_1")
        target_case, _ = case_sets_by_code[target_case_code]
        assert target_case.id is not None
        target_set_id = case_set_ids[target_case_code]
        has_access = target_case_code in expected_case_codes
        member_target_case_code = (
            target_case_code
            if target_case_code in member_ids_by_case_code
            else next(iter(member_ids_by_case_code))
        )
        target_member_id = member_ids_by_case_code[member_target_case_code]
        has_member_access = member_target_case_code in expected_case_codes

        # Explicit and plural reads use the same policy-visible records.
        read_one_set = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.READ_ONE,
                    obj_ids=target_set_id,
                )
            ),
        )
        if has_access:
            assert isinstance(read_one_set, model.CaseSet)
            assert read_one_set.id == target_set_id

        read_some_case_codes = sorted(expected_case_codes) or ["case5_1"]
        read_some_sets = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.READ_SOME,
                    obj_ids=[case_set_ids[code] for code in read_some_case_codes],
                )
            ),
        )
        if has_access:
            assert {case_set.code for case_set in read_some_sets} == expected_case_codes

        exists_one_set = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.EXISTS_ONE,
                    obj_ids=target_set_id,
                )
            ),
        )
        if has_access:
            assert isinstance(exists_one_set, model.CaseSet)
            assert exists_one_set.id == target_set_id
        exists_some_sets = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.EXISTS_SOME,
                    obj_ids=[case_set_ids[code] for code in read_some_case_codes],
                )
            ),
        )
        if has_access:
            assert {case_set.id for case_set in exists_some_sets} == {
                case_set_ids[code] for code in read_some_case_codes
            }

        read_one_member = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=user,
                operation=CrudOperation.READ_ONE,
                obj_ids=target_member_id,
            )
        )
        if has_member_access:
            assert isinstance(read_one_member, model.CaseSetMember)
            assert read_one_member.id == target_member_id
        else:
            assert read_one_member is None

        read_some_members: list[model.CaseSetMember] = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=user,
                operation=CrudOperation.READ_SOME,
                obj_ids=list(member_ids_by_case_code.values()),
            ),
        )
        assert {member.case_set_id for member in read_some_members} == {
            case_set_ids[code]
            for code in expected_case_codes
            if code in member_ids_by_case_code
        }
        exists_one_member = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=user,
                operation=CrudOperation.EXISTS_ONE,
                obj_ids=target_member_id,
            ),
        )
        assert exists_one_member is has_member_access
        exists_some_members: list[bool] = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=user,
                operation=CrudOperation.EXISTS_SOME,
                obj_ids=list(member_ids_by_case_code.values()),
            ),
        )
        assert exists_some_members == [
            case_code in expected_case_codes for case_code in member_ids_by_case_code
        ]

        # Root-seeded empty sets isolate the member create and set mutation operations.
        work_case_sets = [
            _create_operational_case_set(
                self.env,
                root_user,
                target_case,
                f"crud_{uuid4().hex}",
                set(),
            )
            for _ in range(8)
        ]
        work_case_set_ids: list[UUID] = []
        for case_set in work_case_sets:
            assert case_set.id is not None
            work_case_set_ids.append(case_set.id)

        member_one = model.CaseSetMember(
            case_id=target_case.id,
            case_set_id=work_case_set_ids[0],
        )
        created_member_one = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.CREATE_ONE,
                    objs=member_one,
                )
            ),
        )
        if has_access:
            assert isinstance(created_member_one, model.CaseSetMember)

        member_some = [
            model.CaseSetMember(
                case_id=target_case.id,
                case_set_id=case_set_id,
            )
            for case_set_id in work_case_set_ids[1:3]
        ]
        created_members_some = _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.CREATE_SOME,
                    objs=cast(Any, member_some),
                )
            ),
        )
        if has_access:
            assert len(created_members_some) == 2

        update_seed_members = [
            model.CaseSetMember(
                case_id=target_case.id,
                case_set_id=case_set_id,
            )
            for case_set_id in work_case_set_ids[5:8]
        ]
        seeded_members: list[model.CaseSetMember] = self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=root_user,
                operation=CrudOperation.CREATE_SOME,
                objs=cast(Any, update_seed_members),
            )
        )
        assert len(seeded_members) == 3

        # CaseSetMember is documented as immutable; update operations must be denied.
        _assert_access(
            False,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.UPDATE_ONE,
                    objs=seeded_members[0],
                )
            ),
        )
        _assert_access(
            False,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.UPDATE_SOME,
                    objs=cast(Any, seeded_members[1:3]),
                )
            ),
        )

        members_for_delete_all = [
            model.CaseSetMember(
                case_id=target_case.id,
                case_set_id=case_set_id,
            )
            for case_set_id in work_case_set_ids[3:5]
        ]
        _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.CREATE_SOME,
                    objs=cast(Any, members_for_delete_all),
                )
            ),
        )

        # CaseSet updates operate on one object or a list of objects.
        updated_case_set = work_case_sets[0].model_copy(
            update={"description": f"updated_{uuid4().hex}"}
        )
        _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.UPDATE_ONE,
                    objs=updated_case_set,
                )
            ),
        )
        updated_case_sets = [
            case_set.model_copy(update={"description": f"updated_{uuid4().hex}"})
            for case_set in work_case_sets[1:3]
        ]
        _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.UPDATE_SOME,
                    objs=cast(Any, updated_case_sets),
                )
            ),
        )

        # CaseSet DELETE_ALL is intentionally blocked; keep its filter bounded regardless.
        _assert_access(
            False,
            lambda: self.env.app.handle(
                CaseSetCrudCommand(
                    user=user,
                    operation=CrudOperation.DELETE_ALL,
                    query_filter=UuidSetFilter(
                        key="id", members=frozenset(work_case_set_ids)
                    ),
                )
            ),
        )

        member_one_id = created_member_one.id if has_access else target_member_id
        _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.DELETE_ONE,
                    obj_ids=member_one_id,
                )
            ),
        )
        member_some_ids = (
            [member.id for member in created_members_some]
            if has_access
            else [
                member_id
                for case_code, member_id in member_ids_by_case_code.items()
                if case_code not in expected_case_codes
            ][:2]
        )
        _assert_access(
            has_access,
            lambda: self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.DELETE_SOME,
                    obj_ids=member_some_ids,
                )
            ),
        )

        if has_access:
            self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=user,
                    operation=CrudOperation.DELETE_ALL,
                    query_filter=UuidSetFilter(
                        key="case_set_id",
                        members=frozenset(work_case_set_ids[3:5]),
                    ),
                )
            )
            remaining_members: list[model.CaseSetMember] = self.env.app.handle(
                CaseSetMemberCrudCommand(
                    user=root_user,
                    operation=CrudOperation.READ_ALL,
                    query_filter=UuidSetFilter(
                        key="case_set_id",
                        members=frozenset(work_case_set_ids[3:5]),
                    ),
                )
            )
            assert remaining_members == []

        self.env.app.handle(
            CaseSetMemberCrudCommand(
                user=root_user,
                operation=CrudOperation.DELETE_ALL,
                query_filter=UuidSetFilter(
                    key="case_set_id", members=frozenset(work_case_set_ids)
                ),
            )
        )

        if not has_access:
            _assert_access(
                False,
                lambda: self.env.app.handle(
                    CaseSetCrudCommand(
                        user=user,
                        operation=CrudOperation.DELETE_ONE,
                        obj_ids=case_set_ids["case5_1"],
                    )
                ),
            )
            _assert_access(
                False,
                lambda: self.env.app.handle(
                    CaseSetCrudCommand(
                        user=user,
                        operation=CrudOperation.DELETE_SOME,
                        obj_ids=[case_set_ids["case5_1"], case_set_ids["case6_1"]],
                    )
                ),
            )

        self.env.app.handle(
            CaseSetCrudCommand(
                user=root_user,
                operation=CrudOperation.DELETE_ONE,
                obj_ids=work_case_set_ids[0],
            )
        )
        self.env.app.handle(
            CaseSetCrudCommand(
                user=root_user,
                operation=CrudOperation.DELETE_SOME,
                obj_ids=work_case_set_ids[1:],
            )
        )
