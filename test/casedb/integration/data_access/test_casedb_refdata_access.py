"""
This module contains integration tests for casedb reference data access edge cases.

It uses:

- an empty database to begin with, see DevRepositoryConfig.DICT_EMPTY in base_refdata_access.py for configuration
- the definitions in EDGE_CASES from define_edge_cases.py
- the setup_case_data_reference fixture to create reference data and policies for all edge cases defined in define_edge_cases.py,
- and then tests that each user has access to exactly the expected CaseTypes or other reference data

"""

import logging
from typing import cast
from uuid import UUID

import pytest
from rich import print as rich_print

from gen_epix.casedb.domain import command, enum, model
from gen_epix.casedb.domain.command import (
    CaseTypeCrudCommand,
    CaseTypeSetCategoryCrudCommand,
    CaseTypeSetCrudCommand,
    RefColCrudCommand,
    RefDimCrudCommand,
)
from gen_epix.casedb.domain.command.case import ColCrudCommand
from gen_epix.casedb.repositories.sa_model.ontology import Disease
from gen_epix.commondb.domain.enum import AppType
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.fastapp import CrudOperation
from gen_epix.seqdb.domain import enum as seqdb_enum

# Ruff treats local test helpers as first-party imports; Pylint treats ``test`` as stdlib.
# pylint: disable=wrong-import-order
from test.casedb.casedb_test_client import CasedbTestClient as Env
from test.casedb.integration.data_access.base_refdata import (
    DEV_REPOSITORY_CONFIG,
    SKIP_ENDPOINTS,
    TEST_TYPE,
    VERBOSE,
)
from test.casedb.integration.data_access.setup.define_edge_cases_reference import (
    EDGE_CASE_BY_USER,
    EDGE_CASES,
    EdgeCaseSpec,
)

# pylint: enable=wrong-import-order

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


@pytest.fixture(scope="module", name="env")
def get_test_client() -> Env:
    """
    Get a test client for casedb integration tests.

    This fixture initializes a test client with the appropriate configuration for casedb integration tests.
    It uses the DEV_REPOSITORY_CONFIG specified in the base_refdata_access.py file,
    which is set to use an empty dictionary repository for testing edge cases with no data.
    """
    return Env.get_test_client(  # type: ignore[return-value]
        test_type=TEST_TYPE.value,
        app_cfg=CASEDB_APP_CFGS[f"{TEST_TYPE.value}__{DEV_REPOSITORY_CONFIG.value}"],
        verbose=VERBOSE,
        log_level=logging.ERROR,
        use_endpoints=not SKIP_ENDPOINTS,
    )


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
# These fixture arguments enforce setup ordering for each access scenario.
# pylint: disable=unused-argument
class TestcasedbEdgeCasesRefDataAccess:
    """Test ABAC filtering on reference data (CaseType) access across all edge cases.

    Each user in EDGE_CASES represents one combination of org membership, org-level policies,
    and user-level policies. A single parametrized test iterates all specs and asserts that
    the accessible CaseTypes exactly match the expected set declared in EdgeCaseSpec.

    The root user is tested separately as a superuser baseline (not an ABAC edge case).
    """

    env: Env

    @pytest.fixture(autouse=True, scope="class")
    def print_edge_cases(self) -> None:
        """Print the active edge cases once per class run when VERBOSE is enabled."""
        # if VERBOSE:
        #     rich_print(EDGE_CASES)

        # if VERBOSE:
        #     rich_print(env.db[model.User]["org_user1_1"])
        #     rich_print(env.db[model.User]["org_user1_2"])
        #     rich_print(env.db[model.Organization])
        #     rich_print(env.db[model.OrganizationAccessCasePolicy])

        #     rich_print(env.db[model.ColSet])
        #     rich_print(env.db[model.Col])
        #     rich_print(env.db[model.Dim])
        #     rich_print(env.db[model.RefCol])
        #     rich_print(env.db[model.RefDim])

        #     rich_print(env.db[model.DataCollection])

    @pytest.fixture(autouse=True)
    def setup(self, env: Env) -> None:
        """Auto-inject the env fixture into the class."""
        self.env = env

    def get_user(self, user_name: str) -> model.User:
        """Helper method to retrieve a user by name from the test client environment."""
        return self.env.get_obj(model.User, user_name)  # type: ignore[return-value]

    def get_expected_col_ids(self, spec: EdgeCaseSpec) -> set[UUID]:
        """Resolve expected accessible Col IDs from the edge-case contract."""
        expected_case_type_names = set(spec.expected_case_types)
        expected_ref_col_codes = set(spec.expected_ref_cols)
        case_types = cast(dict[str, model.CaseType], self.env.db[model.CaseType])
        visible_case_type_ids = {
            case_type.id
            for case_type in case_types.values()
            if case_type.name in expected_case_type_names and case_type.id is not None
        }
        ref_cols = cast(dict[str, model.RefCol], self.env.db[model.RefCol])
        expected_ref_col_ids = {
            ref_col.id
            for ref_col in ref_cols.values()
            if ref_col.code in expected_ref_col_codes and ref_col.id is not None
        }
        cols = cast(dict[str, model.Col], self.env.db[model.Col])
        return {
            col.id
            for col in cols.values()
            if col.case_type_id in visible_case_type_ids
            and col.ref_col_id in expected_ref_col_ids
            and col.id is not None
        }

    def test_root_user_has_access_to_all_case_types(
        self, setup_case_data_reference: None
    ) -> None:
        """Root user should have access to all CaseTypes regardless of policies (superuser baseline)."""
        root_user = self.env.get_root_user()

        get_cmd = CaseTypeCrudCommand(user=root_user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        assert isinstance(result, list)

        assert len(result) >= 2, "Root user should have access to all CaseTypes"

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_case_type_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """
        For each edge case, assert that the set of accessible CaseTypes exactly matches

        the expected set declared in EdgeCaseSpec — neither more nor less.

        Failure output includes the full edge case description so the cause is immediately clear, example:
          [org_user1_2@org1] org_policies=[case_type_set1], user_policies=[case_type_set2] → expected=[case_type1]
          Missing access:    ∅
          Unexpected access: ['case_type2']
        """

        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])

        get_cmd = CaseTypeCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        actual = {x.name for x in result}
        expected = set(spec.expected_case_types)

        missing = expected - actual
        unexpected = actual - expected

        assert not missing, (
            f"\n{spec.description}"
            f"\n  Missing access:    {sorted(missing) if missing else '∅'}"
        )
        assert not unexpected, (
            f"\n{spec.description}"
            f"\n  Unexpected access: {sorted(unexpected) if unexpected else '∅'}"
        )

    @pytest.mark.skip(reason="LSP-3081")
    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_case_type_set_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """
        For each edge case, assert that the set of accessible CaseTypeSets exactly matches

        the expected set declared in EdgeCaseSpec.expected_case_type_sets — neither more nor less.

        Only CaseTypeSets referenced in org-level policies should be accessible.
        User policies must not grant access to additional CaseTypeSets.
        """
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])

        get_cmd = CaseTypeSetCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        actual = {x.name for x in result}
        expected = set(spec.expected_case_type_sets)

        missing = expected - actual
        unexpected = actual - expected

        assert not missing, (
            f"\n{spec.description}"
            f"\n  Missing access:    {sorted(missing) if missing else '∅'}"
        )
        assert not unexpected, (
            f"\n{spec.description}"
            f"\n  Unexpected access: {sorted(unexpected) if unexpected else '∅'}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_case_type_set_member_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """Only expose memberships for case types visible to the organization.

        User-level case policies must not broaden reference-data visibility.
        """
        user = self.get_user(spec.user_name)
        expected_case_type_names = set(spec.expected_case_types)
        case_types = cast(dict[str, model.CaseType], self.env.db[model.CaseType])
        case_type_set_members = cast(
            dict[str, model.CaseTypeSetMember],
            self.env.db[model.CaseTypeSetMember],
        )
        expected_case_type_ids = {
            case_type.id
            for case_type in case_types.values()
            if case_type.name in expected_case_type_names and case_type.id is not None
        }

        result = self.env.app.handle(
            command.CaseTypeSetMemberCrudCommand(
                user=user, operation=CrudOperation.READ_ALL
            )
        )
        assert isinstance(result, list)
        actual = {(member.case_type_set_id, member.case_type_id) for member in result}
        expected = {
            (member.case_type_set_id, member.case_type_id)
            for member in case_type_set_members.values()
            if member.case_type_id in expected_case_type_ids
        }

        assert actual == expected, (
            f"\n{spec.description}"
            f"\n  Expected memberships: {sorted(expected)}"
            f"\n  Actual memberships:   {sorted(actual)}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_col_set_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """Return ColSets with at least one accessible Col."""
        user = self.get_user(spec.user_name)
        accessible_col_ids = self.get_expected_col_ids(spec)
        members = cast(dict[str, model.ColSetMember], self.env.db[model.ColSetMember])
        expected_col_set_ids = {
            member.col_set_id
            for member in members.values()
            if member.col_id in accessible_col_ids
        }

        result = self.env.app.handle(
            command.ColSetCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        )
        assert isinstance(result, list)
        actual_col_set_ids = {x.id for x in result if x.id is not None}

        assert actual_col_set_ids == expected_col_set_ids, (
            f"\n{spec.description}"
            f"\n  Expected ColSets: {sorted(expected_col_set_ids)}"
            f"\n  Actual ColSets:   {sorted(actual_col_set_ids)}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_col_set_member_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """Return membership rows only for accessible Cols."""
        user = self.get_user(spec.user_name)
        accessible_col_ids = self.get_expected_col_ids(spec)
        col_set_members = cast(
            dict[str, model.ColSetMember], self.env.db[model.ColSetMember]
        )
        expected = {
            (member.col_set_id, member.col_id)
            for member in col_set_members.values()
            if member.col_id in accessible_col_ids
        }

        result = self.env.app.handle(
            command.ColSetMemberCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        )
        assert isinstance(result, list)
        actual = {(member.col_set_id, member.col_id) for member in result}

        assert actual == expected, (
            f"\n{spec.description}"
            f"\n  Expected memberships: {sorted(expected)}"
            f"\n  Actual memberships:   {sorted(actual)}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_ref_col_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """
        For each edge case, assert that the set of accessible cols exactly matches

        the expected set declared in EdgeCaseSpec.expected_ref_cols — neither more nor less.

        Accessible cols are derived from accessible Cols (via org access policies only).
        User policies must not grant access to additional cols.
        """
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])

        get_cmd = RefColCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        actual = {x.code for x in result} if isinstance(result, list) else set()
        expected = set(spec.expected_ref_cols)

        missing = expected - actual
        unexpected = actual - expected

        assert not missing, (
            f"\n{spec.description}"
            f"\n  Missing access:    {sorted(missing) if missing else '∅'}"
        )
        assert not unexpected, (
            f"\n{spec.description}"
            f"\n  Unexpected access: {sorted(unexpected) if unexpected else '∅'}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_ref_dim_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """
        For each edge case, assert that the set of accessible ref_dims exactly matches

        the expected set declared in EdgeCaseSpec.expected_ref_dims — neither more nor less.

        Accessible ref_dims are derived from accessible Cols (via org access policies only).
        User policies must not grant access to additional ref_dims.
        """
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print([x for x in EDGE_CASES if x.user_name == user.name])

        get_cmd = RefDimCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        actual = {x.code for x in result} if isinstance(result, list) else set()
        expected = set(spec.expected_ref_dims)

        missing = expected - actual
        unexpected = actual - expected

        assert not missing, (
            f"\n{spec.description}"
            f"\n  Missing access:    {sorted(missing) if missing else '∅'}"
        )
        assert not unexpected, (
            f"\n{spec.description}"
            f"\n  Unexpected access: {sorted(unexpected) if unexpected else '∅'}"
        )

    def test_disease_access_matches_all(self, setup_case_data_reference: None) -> None:
        """
        take first edge case spec as a representative case (since disease access is not expected to vary across cases in this setup)

        and assert that the set of accessible diseases matches all diseases, get them from env.db since they are created there by setup_case_data_reference
        """

        spec = EDGE_CASES[
            0
        ]  # Random spec since access is expected to be the same across cases for this reference data type
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])
            rich_print(self.env.db[model.Disease])

        get_cmd = command.DiseaseCrudCommand(
            user=user, operation=CrudOperation.READ_ALL
        )
        result: list[Disease] = self.env.app.handle(get_cmd)
        actual = {x.name for x in result}

        # get all diseases from env.db since they are created there by setup_case_data_reference
        expected = {x.name for x in self.env.db[model.Disease].values()}

        assert actual == expected, (
            f"\n{spec.description}"
            f"\n  Expected access to all diseases: {sorted(expected)}"
            f"\n  Actual access: {sorted(actual) if actual else '∅'}"
        )

    def test_etiological_agent_access_matches_all(
        self, setup_case_data_reference: None
    ) -> None:
        """
        similar to test_disease_access_matches_all but for etiological agents instead of diseases,

         since both are created as reference data in setup_case_data_reference and not expected to be filtered by access policies in this setup
        """
        spec = EDGE_CASES[
            0
        ]  # Random spec since access is expected to be the same across cases for this reference data type
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])
            rich_print(self.env.db[model.EtiologicalAgent])

        get_cmd = command.EtiologicalAgentCrudCommand(
            user=user, operation=CrudOperation.READ_ALL
        )
        result: list[model.EtiologicalAgent] = self.env.app.handle(get_cmd)
        actual = {x.name for x in result}
        expected = {x.name for x in self.env.db[model.EtiologicalAgent].values()}

        assert actual == expected, (
            f"\n{spec.description}"
            f"\n  Expected access to all etiological agents: {sorted(expected)}"
            f"\n  Actual access: {sorted(actual) if actual else '∅'}"
        )

    def test_case_type_set_category_access_matches_all(
        self, setup_case_data_reference: None
    ) -> None:
        """
        Assert that all created CaseTypeSet categories are accessible to any user,

        since category access is not filtered by access policies in this setup.
        """
        spec = EDGE_CASES[
            0
        ]  # Random spec since access is expected to be the same across cases for this reference data type
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])
            rich_print(self.env.db[model.CaseTypeSetCategory])

        get_cmd = CaseTypeSetCategoryCrudCommand(
            user=user, operation=CrudOperation.READ_ALL
        )
        result: list[model.CaseTypeSetCategory] = self.env.app.handle(get_cmd)
        actual = {x.name for x in result}
        expected = {x.name for x in self.env.db[model.CaseTypeSetCategory].values()}

        assert actual == expected, (
            f"\n{spec.description}"
            f"\n  Expected access to all CaseTypeSet categories: {sorted(expected)}"
            f"\n  Actual access: {sorted(actual) if actual else '\u2205'}"
        )

    @pytest.mark.parametrize(
        "spec",
        EDGE_CASES,
        ids=[x.user_name for x in EDGE_CASES],
    )
    def test_col_access_matches_expected(
        self, spec: EdgeCaseSpec, setup_case_data_reference: None
    ) -> None:
        """
        For each edge case, assert that the set of accessible cols exactly matches

        the expected set declared in EdgeCaseSpec.expected_cols — neither more nor less.

        Accessible cols are derived from accessible case type cols (via org access policies only).
        User policies must not grant access to additional cols.
        """
        user = self.get_user(spec.user_name)

        if VERBOSE:
            rich_print(EDGE_CASE_BY_USER[spec.user_name])

        get_cmd = ColCrudCommand(user=user, operation=CrudOperation.READ_ALL)
        result = self.env.app.handle(get_cmd)

        actual = {x.code for x in result} if isinstance(result, list) else set()
        expected = set(spec.expected_cols)

        missing = expected - actual
        unexpected = actual - expected

        assert not missing, (
            f"\n{spec.description}"
            f"\n  Missing access:    {sorted(missing) if missing else '∅'}"
        )
        assert not unexpected, (
            f"\n{spec.description}"
            f"\n  Unexpected access: {sorted(unexpected) if unexpected else '∅'}"
        )
