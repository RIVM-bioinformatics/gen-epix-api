# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

import logging
from collections.abc import Iterable
from copy import deepcopy
from datetime import datetime
from typing import Any, cast
from uuid import UUID

import pytest

from gen_epix import fastapp
from gen_epix.casedb.domain import command, enum, model
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.commondb.domain.enum import AppType, DevRepositoryConfig
from gen_epix.commondb.domain.enum import Role as CommonRole
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.commondb.test.util import set_log_level
from gen_epix.fastapp import CrudOperation, PermissionType, exc
from gen_epix.fastapp.model import Permission
from gen_epix.filter import CompositeFilter, StringSetFilter
from gen_epix.filter.enum import LogicalOperator
from gen_epix.seqdb.domain import command as seqdb_command
from gen_epix.seqdb.domain import enum as seqdb_enum
from gen_epix.seqdb.domain import model as seqdb_model
from test.casedb.casedb_test_client import CasedbTestClient as Env
from test.test_client.enum import (
    EnumTestType as EnumTestType,  # to avoid PyTest warning
)

TEST_TYPE = EnumTestType.CASEDB_INTEGRATION_CASE_ACCESS

SKIP_ENDPOINTS = False
VERBOSE = False
DEV_REPOSITORY_CONFIG = DevRepositoryConfig.DICT_DEMO
# DEV_REPOSITORY_CONFIG = DevRepositoryConfig.SA_SQLITE_DEMO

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
    # explicitly set log level for seqdb
    set_log_level("seqdb", logging.ERROR)

    return Env.get_test_client(  # type: ignore[return-value]
        test_type=TEST_TYPE.value,
        app_cfg=CASEDB_APP_CFGS[f"{TEST_TYPE.value}__{DEV_REPOSITORY_CONFIG.value}"],
        verbose=VERBOSE,
        log_level=logging.ERROR,
        use_endpoints=not SKIP_ENDPOINTS,
    )


@pytest.fixture(name="no_seqdb_env")
def get_no_seqdb_test_client() -> Env:
    """Create a demo casedb client whose seqdb dependency is unavailable."""
    app_cfg = deepcopy(
        CASEDB_APP_CFGS[f"{TEST_TYPE.value}__{DEV_REPOSITORY_CONFIG.value}"]
    )
    app_cfg._name = f"{app_cfg.name}__NO_SEQDB"
    seqdb_props = cast(dict[str, Any], app_cfg.cfg)["service"]["seqdb"]["props"]
    seqdb_props["no_client"] = {
        "app_cfg": seqdb_props["local_client"]["app_cfg"],
    }
    seqdb_props["seqdb_client_type"] = "NONE"

    return Env.get_test_client(  # type: ignore[return-value]
        test_type=TEST_TYPE.value,
        app_cfg=app_cfg,
        verbose=VERBOSE,
        log_level=logging.ERROR,
        use_endpoints=not SKIP_ENDPOINTS,
    )


@pytest.mark.scenario_ids(
    "TC-RBAC-04-07",
    "TC-RBAC-04-20",
    "TC-RBAC-04-10",
    "TC-RBAC-04-12",
    "TC-RBAC-04-06",
    "TC-RBAC-04-06",
    "TC-RBAC-04-08",
    "TC-RBAC-04-09",
)
class TestContent:
    def test_retrieve_protocols_without_seqdb(self, no_seqdb_env: Env) -> None:
        """Raise ServiceUnavailableError when casedb has no seqdb application."""
        root_user = no_seqdb_env.get_root_user()
        cases = no_seqdb_env.handle(
            command.CaseCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            ),
            use_endpoint=False,
        )
        assert cases

        with pytest.raises(
            exc.ServiceUnavailableError,
            match="No App available for handling commands",
        ):
            no_seqdb_env.handle(
                command.RetrieveProtocolsCommand(
                    user=root_user,
                    protocol_type=seqdb_enum.ProtocolType.SEQUENCING,
                ),
                use_endpoint=False,
            )

        with pytest.raises(
            exc.ServiceUnavailableError,
            match="No App available for handling commands",
        ):
            no_seqdb_env.handle(
                command.RetrieveProtocolsCommand(
                    user=root_user,
                    protocol_type=seqdb_enum.ProtocolType.SEQUENCING,
                ),
                use_endpoint=True,
            )

    def test_update_case_created_in_data_collection_endpoint(self, env: Env) -> None:
        app = env.app
        app_impl: AppImplDetails = app.impl
        root_user = env.get_root_user()
        cases: list[model.Case] = app.handle(
            command.CaseCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        data_collections: list[model.DataCollection] = app.handle(
            command.DataCollectionCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        assert len(cases) >= 2
        assert len(data_collections) >= 2

        target_cases = cases[:2]
        original_data_collection_ids = [
            case.created_in_data_collection_id for case in target_cases
        ]
        replacement_data_collection_id = next(
            data_collection.id
            for data_collection in data_collections
            if data_collection.id not in original_data_collection_ids
        )
        update_command = command.UpdateCaseCreatedInDataCollectionCommand(
            user=root_user,
            case_ids=[case.id for case in target_cases],  # type: ignore[misc]
            target_created_in_data_collection_id=replacement_data_collection_id,  # type: ignore[arg-type]
        )

        updated_case_ids, response = env.handle(update_command, return_response=True)

        assert response.status_code == 200
        assert set(updated_case_ids) == {case.id for case in target_cases}
        stored_cases: list[model.Case] = app.handle(
            command.CaseCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_SOME,
                obj_ids=[case.id for case in target_cases],  # type: ignore[misc]
            )
        )
        assert [case.created_in_data_collection_id for case in stored_cases] == [
            replacement_data_collection_id,
        ] * len(target_cases)

        users: list[model.User] = app.handle(
            command.UserCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        org_user = next(
            user
            for user in users
            if app_impl.role_map[CommonRole.ORG_USER] in user.roles
        )
        update_as_org_user = update_command.model_copy(update={"user": org_user})
        with pytest.raises(exc.UnauthorizedAuthError):
            env.handle(update_as_org_user)

        with pytest.raises(exc.InvalidIdsError):
            env.handle(
                command.UpdateCaseCreatedInDataCollectionCommand(
                    user=root_user,
                    case_ids=[target_cases[0].id, UUID(int=0)],  # type: ignore[list-item]
                    target_created_in_data_collection_id=original_data_collection_ids[
                        0
                    ],
                )
            )
        unchanged_cases: list[model.Case] = app.handle(
            command.CaseCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_SOME,
                obj_ids=[case.id for case in target_cases],  # type: ignore[misc]
            )
        )
        assert [case.created_in_data_collection_id for case in unchanged_cases] == [
            replacement_data_collection_id,
            replacement_data_collection_id,
        ]

    def test_content(self, env: Env) -> None:

        # import pyinstrument

        # profiler = pyinstrument.Profiler(async_mode="enabled")
        # profiler.start()

        app = env.app
        app_impl: AppImplDetails = app.impl

        # Get root user
        root_user = env.get_root_user()
        env.set_obj(root_user)
        root_permissions: set[Permission] = app.handle(
            command.RetrieveOwnPermissionsCommand(user=root_user)
        )

        # Get all users and permissions
        users: list[model.User] = app.handle(
            command.UserCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        permissions = app.domain.permissions

        # Get org admin, org admin policies and corresponding org users
        org_admin_policies = app.handle(
            command.OrganizationAdminPolicyCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        org_admin_user: model.User = [
            x for x in users if x.id == org_admin_policies[0].user_id
        ][0]
        org_admin_permissions: set[Permission] = app.handle(
            command.RetrieveOwnPermissionsCommand(user=org_admin_user)
        )

        # # --------------------------------------------------------------------------------------

        # # Code for performance profiling of a code chunk
        # import pyinstrument

        # profiler = pyinstrument.Profiler(async_mode="enabled")
        # profiler.start()

        # t0 = datetime.datetime.now()

        # t1 = datetime.datetime.now()
        # print(f"\n\n\n\nRetrieveCaseSetStatsCommand took {t1 - t0}\n\n\n\n")
        # profiler.stop()
        # dir = Path("./test/output/performance")
        # if not dir.exists():
        #     dir.mkdir()
        # with open(
        #     dir
        #     / f"performance.{datetime.datetime.now().isoformat().replace(':', '.')}.case_set_stats.{DEV_REPOSITORY_CONFIG.value}.html",
        #     "w",
        # ) as f:
        #     f.write("".join(profiler.output_html()))
        # return

        # # --------------------------------------------------------------------------------------

        # Get organization level policies
        org_access_case_policies = app.handle(
            command.OrganizationAccessCasePolicyCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        org_share_case_policies = app.handle(
            command.OrganizationShareCasePolicyCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ALL,
            )
        )

        # Get org user
        user_access_case_policies: list[model.UserAccessCasePolicy] = app.handle(
            command.UserAccessCasePolicyCrudCommand(
                user=org_admin_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        org_users: list[model.User] = [
            x
            for x in users
            if x.id in {y.user_id for y in user_access_case_policies}
            and app_impl.role_map[CommonRole.ORG_USER] in x.roles
            and len(x.roles) == 1
        ]
        org_user = org_users[0]
        org_user_permissions: set[Permission] = app.handle(
            command.RetrieveOwnPermissionsCommand(user=org_user)
        )

        # Invite an org user as org admin user
        new_user = model.User(
            key="new_user@example.com",
            email="new_user@example.com",
            organization_id=org_admin_user.organization_id,
            roles={app_impl.role_map[CommonRole.ORG_USER]},
        )
        new_user_invitation: model.UserInvitation = app.handle(
            command.InviteUserCommand(
                user=org_admin_user,
                key=new_user.key,
                email=new_user.email,
                organization_id=new_user.organization_id,
                roles=new_user.roles,
            )
        )
        new_user_in_db: model.User = app.handle(
            command.RegisterInvitedUserCommand(
                user=new_user,
                token=new_user_invitation.token,
            )
        )

        # Get constraints on user invitation
        user_invitation_constraints = app.handle(
            command.RetrieveInviteUserConstraintsCommand(
                user=org_admin_user,
            )
        )

        # Get some refdata as org user
        case_types: list[model.CaseType] = app.handle(
            command.CaseTypeCrudCommand(
                user=org_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        case_sets: list[model.CaseSet] = app.handle(
            command.CaseSetCrudCommand(
                user=org_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        concept_sets: list[model.ConceptSet] = app.handle(
            command.ConceptSetCrudCommand(
                user=org_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        concepts: list[model.Concept] = app.handle(
            command.ConceptCrudCommand(
                user=org_user,
                operation=CrudOperation.READ_ALL,
            )
        )
        concept_ids_by_set = {
            concept_set.id: [
                x.id for x in concepts if x.concept_set_id == concept_set.id
            ]
            for concept_set in concept_sets
        }

        # Try testing for existing of some objects
        case_types_exist: list[bool] = app.handle(
            command.CaseTypeCrudCommand(
                user=org_user,
                operation=CrudOperation.EXISTS_SOME,
                obj_ids=[cast(UUID, x.id) for x in case_types] + [NULL_ID],
            )
        )
        # All existing case types should return True, and the NULL_ID should return False
        assert case_types_exist[:-1] == [True] * (len(case_types_exist) - 1)
        assert case_types_exist[-1] is False

        # Try testing for existence of a single object
        case_type_exists: bool = app.handle(
            command.CaseTypeCrudCommand(
                user=org_user,
                operation=CrudOperation.EXISTS_ONE,
                obj_ids=cast(UUID, case_types[0].id),
            )
        )
        assert case_type_exists is True
        case_type_exists = app.handle(
            command.CaseTypeCrudCommand(
                user=org_user,
                operation=CrudOperation.EXISTS_ONE,
                obj_ids=NULL_ID,
            )
        )
        assert case_type_exists is False

        # Get CaseType and and case set stats
        case_stats = app.handle(command.RetrieveCaseTypeStatsCommand(user=org_user))
        case_set_stats = app.handle(command.RetrieveCaseSetStatsCommand(user=org_user))

        # Go over all CaseTypes with data
        found_some_similar_cases = False
        found_some_seq_distances = False
        retrieved_some_sequences = False
        first_seq_distance_case_data: (
            tuple[model.CompleteCaseType, model.Col, list[UUID]] | None
        ) = None
        has_cases_case_type_ids = {x.case_type_id for x in case_stats if x.n_cases > 0}
        for case_type in case_types:
            if VERBOSE:
                print(f"Checking CaseType {case_type.name}")
            assert case_type.id is not None
            if case_type.id not in has_cases_case_type_ids:
                continue
            complete_case_type: model.CompleteCaseType = app.handle(
                command.RetrieveCompleteCaseTypeCommand(
                    user=org_user,
                    case_type_id=case_type.id,
                )
            )
            assert complete_case_type.id is not None
            if len(complete_case_type.cols) <= 1:
                continue

            # Retrieve cases based on a filter
            # print(f"Retrieving cases for CaseType {complete_case_type.name}")
            filters: list = []
            for col in complete_case_type.cols.values():
                ref_col = complete_case_type.ref_cols[col.ref_col_id]
                if ref_col.concept_set_id:
                    # Create a filter for a portion of the terms in the concept set
                    filters.append(
                        StringSetFilter(
                            type="CONCEPT_SET",
                            key=str(col.id),
                            members={  # type: ignore[arg-type]
                                str(x)
                                for i, x in enumerate(
                                    concept_ids_by_set[ref_col.concept_set_id]
                                )
                                if i // 4 == 0  # Keep only a portion of the terms
                            },
                        )
                    )
            case_query_result: model.CaseQueryResult = app.handle(
                command.RetrieveCasesByQueryCommand(
                    user=org_user,
                    case_query=model.CaseQuery(
                        case_type_id=complete_case_type.id,
                        filter=(
                            CompositeFilter(
                                type="COMPOSITE",
                                filters=filters,
                                operator=LogicalOperator.OR,
                            )
                            if filters
                            else None
                        ),
                    ),
                )
            )
            case_ids = case_query_result.case_ids
            case_ids = case_ids[0:10]
            cases = app.handle(
                command.RetrieveCasesByIdCommand(
                    user=org_user,
                    case_type_id=complete_case_type.id,
                    case_ids=case_ids,
                )
            )
            if len(case_ids) > 100:
                # Too high load for this test
                continue

            # Retrieve phylogenetic tree
            found_similar_cases = False
            dist_cols = [
                x
                for x in complete_case_type.cols.values()
                if complete_case_type.ref_cols[x.ref_col_id].col_type
                == enum.ColType.GENETIC_DISTANCE
            ]
            similar_cases_retval = command.RetrieveSimilarCasesReturnValue(cases=[])
            for dist_col in dist_cols:
                assert dist_col is not None
                assert dist_col.id is not None
                for tree_algorithm_code in dist_col.tree_algorithm_codes or []:
                    if VERBOSE:
                        print(
                            f"\tRetrieving phylogenetic tree for {dist_col.code} using tree algorithm {tree_algorithm_code}"
                        )
                    phylogenetic_tree: model.PhylogeneticTree = app.handle(
                        command.RetrievePhylogeneticTreeByCasesCommand(
                            user=org_user,
                            case_type_id=complete_case_type.id,
                            genetic_distance_col_id=dist_col.id,
                            tree_algorithm=tree_algorithm_code,
                            case_ids=case_ids,
                        )
                    )
                    assert phylogenetic_tree.leaf_ids is not None
                    assert phylogenetic_tree.profile_ids is not None
                    assert len(phylogenetic_tree.leaf_ids) == len(
                        phylogenetic_tree.profile_ids
                    )
                    assert phylogenetic_tree.newick_repr.rstrip().endswith(";")
                    assert all(
                        str(leaf_id) in phylogenetic_tree.newick_repr
                        for leaf_id in phylogenetic_tree.leaf_ids
                    )
                    if not set(phylogenetic_tree.leaf_ids).issubset(set(case_ids)):
                        raise ValueError("Leaf IDs should be a subset of the case IDs")

                    # retrieve similar cases
                    similar_cases_retval = app.handle(
                        command.RetrieveSimilarCasesCommand(
                            user=org_user,
                            case_type_id=complete_case_type.id,
                            genetic_distance_col_id=dist_col.id,
                            case_ids=case_ids[0:5],
                            max_distance=20,
                        )
                    )
                    if len(similar_cases_retval.cases) > 0:
                        found_similar_cases = True

                # profiler = pyinstrument.Profiler(async_mode="enabled")
                # profiler.start()

                candidate_distance_case_ids = [
                    case.id for case in cases if case.content.get(dist_col.id)
                ]

                candidate_distance_case_id_set = set(candidate_distance_case_ids)
                case_profile_ids = {
                    case.id: UUID(profile_id)
                    for case in cases
                    if case.id in candidate_distance_case_id_set
                    and (profile_id := case.content.get(dist_col.id))
                }
                if not case_profile_ids:
                    continue
                dist_ref_col = complete_case_type.ref_cols[dist_col.ref_col_id]
                distance_protocol: model.GeneticDistanceProtocol = app.handle(
                    command.GeneticDistanceProtocolCrudCommand(
                        user=org_user,
                        operation=CrudOperation.READ_ONE,
                        obj_ids=dist_ref_col.genetic_distance_protocol_id,
                    )
                )
                stored_distances: list[seqdb_model.FilteredSeqDistance] = app.handle(
                    seqdb_command.RetrieveSeqDistancesBySeqProfilesCommand(
                        user=org_user,
                        seq_profile_ids=list(set(case_profile_ids.values())),
                        protocol_id=distance_protocol.seqdb_seq_distance_protocol_id,
                    )
                )
                stored_profile_ids = {x.seq_profile_id for x in stored_distances}
                requested_distance_case_ids = [
                    case_id
                    for case_id in candidate_distance_case_ids
                    if case_profile_ids[case_id] in stored_profile_ids
                ]
                if not requested_distance_case_ids:
                    continue
                missing_distance_content_case_ids = [
                    case_id
                    for case_id in case_ids
                    if case_id not in candidate_distance_case_id_set
                ]
                if missing_distance_content_case_ids:
                    filtered_content_case_ids = [
                        *requested_distance_case_ids,
                        *missing_distance_content_case_ids,
                    ]
                    filtered_content_distances: list[model.CaseSeqDistance] = (
                        app.handle(
                            command.RetrieveSeqDistancesByCasesCommand(
                                user=org_user,
                                case_type_id=complete_case_type.id,
                                genetic_distance_col_id=dist_col.id,
                                case_ids=filtered_content_case_ids,
                                filter_other_cases=True,
                            )
                        )
                    )
                    distances_by_case_id = {
                        distance.id: distance for distance in filtered_content_distances
                    }
                    assert set(distances_by_case_id) == set(filtered_content_case_ids)
                    assert all(
                        distances_by_case_id[case_id].distances == {}
                        for case_id in missing_distance_content_case_ids
                    )

                seq_distances: list[model.CaseSeqDistance] = app.handle(
                    command.RetrieveSeqDistancesByCasesCommand(
                        user=org_user,
                        case_type_id=complete_case_type.id,
                        genetic_distance_col_id=dist_col.id,
                        case_ids=requested_distance_case_ids,
                        filter_other_cases=True,
                    )
                )

                # profiler.stop()
                # print(profiler.output_text())
                # with open(env.test_dir / f"{uuid4()}", "w") as f:
                #     f.write("".join(profiler.output_text()))

                assert all(
                    isinstance(seq_distance, model.CaseSeqDistance)
                    for seq_distance in seq_distances
                )
                distance_case_ids = [seq_distance.id for seq_distance in seq_distances]
                assert len(distance_case_ids) == len(set(distance_case_ids))
                assert set(distance_case_ids).issubset(set(case_ids))
                if seq_distances:
                    found_some_seq_distances = True
                if (
                    first_seq_distance_case_data is None
                    and len(requested_distance_case_ids) >= 2
                ):
                    first_seq_distance_case_data = (
                        complete_case_type,
                        dist_col,
                        requested_distance_case_ids,
                    )

            if found_similar_cases:
                found_some_similar_cases = True
                assert len(dist_cols) >= 1
                # assert that any item in similar_case_ids is a UUID
                for case_id_and_date in similar_cases_retval.cases:
                    assert isinstance(case_id_and_date.id, UUID)
                    assert isinstance(case_id_and_date.timed_at, datetime)

            # Retrieve genetic sequence
            genetic_sequence_cols = [
                x
                for x in complete_case_type.cols.values()
                if complete_case_type.ref_cols[x.ref_col_id].col_type
                == enum.ColType.GENETIC_SEQUENCE
            ]
            for genetic_sequence_col in genetic_sequence_cols:
                has_seq_case_ids = [
                    x.id for x in cases if x.content.get(genetic_sequence_col.id)
                ]
                if not has_seq_case_ids:
                    continue

                # Retrieve genetic sequences in FASTA format
                if VERBOSE:
                    print("\tRetrieving genetic sequences")
                try:
                    fasta_iterator: Iterable[str] = app.handle(
                        command.RetrieveGeneticSequenceFastaByCaseCommand(
                            user=org_user,
                            case_type_id=complete_case_type.id,
                            case_ids=has_seq_case_ids[0:1],
                            genetic_sequence_col_id=genetic_sequence_col.id,  # type: ignore[arg-type]
                        )
                    )
                except exc.InvalidIdsError:
                    # To get around possible issues in the test data not related to actually retrieving the sequences
                    continue
                if not fasta_iterator:
                    raise ValueError("generator should not be empty")
                # convert generator to string
                try:
                    fasta_str = "\n".join(fasta_iterator)
                except exc.InvalidIdsError:
                    # To get around possible issues in the test data not related to actually retrieving the sequences
                    continue
                if not fasta_str.startswith(">"):
                    raise ValueError("FASTA string should start with '>'")
                if "\n" not in fasta_str:
                    raise ValueError("FASTA string should contain new lines")
                retrieved_some_sequences = True
                # Retrieve SequencingProtocols
                sequencing_protocols: list[seqdb_model.Protocol] = app.handle(
                    command.RetrieveProtocolsCommand(
                        user=org_user,
                        protocol_type=seqdb_enum.ProtocolType.SEQUENCING,
                    )
                )
                if not sequencing_protocols:
                    raise ValueError("Library prep protocols should not be None")
                for sequencing_protocol in sequencing_protocols:
                    if not sequencing_protocol.id:
                        raise ValueError("Library prep protocol ID should not be empty")
                # Retrieve AssemblyProtocols
                assembly_protocols: list[seqdb_model.Protocol] = app.handle(
                    command.RetrieveProtocolsCommand(
                        user=org_user,
                        protocol_type=seqdb_enum.ProtocolType.ASSEMBLY,
                    )
                )
                if not assembly_protocols:
                    raise ValueError("Assembly protocols should not be None")
                for assembly_protocol in assembly_protocols:
                    if not assembly_protocol.id:
                        raise ValueError("Assembly protocol ID should not be empty")

        if not found_some_similar_cases:
            raise ValueError(
                "Did not find similar cases for any CaseType, cannot validate RetrieveSimilarCasesCommand"
            )
        if not found_some_seq_distances:
            raise ValueError(
                "Did not retrieve sequence distances for any CaseType, cannot validate RetrieveSeqDistancesByCasesCommand"
            )
        if not retrieved_some_sequences:
            raise ValueError(
                "Did not retrieve any genetic sequences for any CaseType, cannot validate RetrieveGeneticSequenceFastaByCaseCommand"
            )

        if first_seq_distance_case_data is None:
            raise ValueError(
                "Did not find two cases for any CaseType, cannot validate read_max_n_cases"
            )
        limit_case_type, limit_dist_col, limit_case_ids = first_seq_distance_case_data
        original_case_type: model.CaseType = app.handle(
            command.CaseTypeCrudCommand(
                user=root_user,
                operation=CrudOperation.READ_ONE,
                obj_ids=limit_case_type.id,
            )
        )
        limited_case_type = original_case_type.model_copy(
            update={
                "props": original_case_type.props.model_copy(
                    update={"read_max_n_cases": 1}
                )
            }
        )
        app.handle(
            command.CaseTypeCrudCommand(
                user=root_user,
                operation=CrudOperation.UPDATE_ONE,
                objs=limited_case_type,
            )
        )
        try:
            with pytest.raises(exc.RequestLimitExceededAuthError) as limit_error:
                app.handle(
                    command.RetrieveSeqDistancesByCasesCommand(
                        user=root_user,
                        case_type_id=limit_case_type.id,
                        genetic_distance_col_id=limit_dist_col.id,
                        case_ids=limit_case_ids[:2],
                        filter_other_cases=True,
                    )
                )
            if hasattr(limit_error.value, "code"):
                assert limit_error.value.code == "f9c1adb2"
        finally:
            app.handle(
                command.CaseTypeCrudCommand(
                    user=root_user,
                    operation=CrudOperation.UPDATE_ONE,
                    objs=original_case_type,
                )
            )

        # Go over all case sets
        for case_set in case_sets:
            case_query_result = app.handle(
                command.RetrieveCasesByQueryCommand(
                    user=org_user,
                    case_query=model.CaseQuery(
                        case_type_id=case_set.case_type_id,
                    ),
                )
            )
            case_ids = case_query_result.case_ids
            cases = app.handle(
                command.RetrieveCasesByIdCommand(
                    user=org_user,
                    case_ids=case_ids,
                    case_type_id=case_set.case_type_id,
                )
            )

        # Read all for all models with read permission
        for model_class, command_class in app._model_crud_command_map.items():
            model_permissions: frozenset[fastapp.Permission] = (  # type: ignore[assignment]
                app.domain.get_permissions_for_command(command_class)
            )
            if PermissionType.READ not in {
                x.permission_type for x in model_permissions
            }:
                continue
            app.handle(
                command_class(
                    user=org_user,
                    operation=CrudOperation.READ_ALL,
                )
            )

        # profiler.stop()
        # with open(env.test_dir / f"content.performance.html", "w") as f:
        #     f.write("".join(profiler.output_html()))
        # with open(env.test_dir / f"content.performance.html", "w") as f:
        #     f.write("".join(profiler.output_html()))

    def test_retrieve_is_own_cases(self, env: Env) -> None:
        """
        Happy-path test for RetrieveIsOwnCasesCommand.

        Finds an org user whose organization has at least one private data
        collection, locates cases that were created in that collection, and
        verifies the command returns True for every one of those cases.
        """
        app = env.app
        app_impl: AppImplDetails = app.impl

        root_user = env.get_root_user()
        users: list[model.User] = app.handle(
            command.UserCrudCommand(user=root_user, operation=CrudOperation.READ_ALL)
        )
        org_access_case_policies: list[model.OrganizationAccessCasePolicy] = app.handle(
            command.OrganizationAccessCasePolicyCrudCommand(
                user=root_user, operation=CrudOperation.READ_ALL
            )
        )
        orgs_with_private_dc: set[UUID] = {
            x.organization_id for x in org_access_case_policies if x.is_private
        }

        all_org_users: list[model.User] = [
            x
            for x in users
            if app_impl.role_map[CommonRole.ORG_USER] in x.roles and len(x.roles) == 1
        ]

        org_user: model.User | None = None
        private_dc_ids: set[UUID] = set()

        # Select an ORG_USER from an organization with private data
        # collections AND who has cases in those collections
        for candidate_user in all_org_users:
            if candidate_user.organization_id not in orgs_with_private_dc:
                continue

            # Check if this user has any cases in their private data collections
            candidate_private_dc_ids: set[UUID] = {
                x.data_collection_id
                for x in org_access_case_policies
                if x.is_private and x.organization_id == candidate_user.organization_id
            }

            candidate_case_types: list[model.CaseType] = app.handle(
                command.CaseTypeCrudCommand(
                    user=candidate_user, operation=CrudOperation.READ_ALL
                )
            )
            candidate_case_stats = app.handle(
                command.RetrieveCaseTypeStatsCommand(user=candidate_user)
            )
            has_cases_ct_ids: set[UUID] = {
                x.case_type_id for x in candidate_case_stats if x.n_cases > 0
            }

            # Check if any case type has cases in private data collections
            found_own_cases = False
            for case_type in candidate_case_types:
                assert case_type.id is not None
                if case_type.id not in has_cases_ct_ids:
                    continue
                q_result: model.CaseQueryResult = app.handle(
                    command.RetrieveCasesByQueryCommand(
                        user=candidate_user,
                        case_query=model.CaseQuery(case_type_id=case_type.id),
                    )
                )
                if not q_result.case_ids:
                    continue
                candidate_cases: list[model.Case] = app.handle(
                    command.RetrieveCasesByIdCommand(
                        user=candidate_user,
                        case_type_id=case_type.id,
                        case_ids=q_result.case_ids[:20],
                    )
                )
                if any(
                    x.created_in_data_collection_id in candidate_private_dc_ids
                    for x in candidate_cases
                ):
                    found_own_cases = True
                    break

            if found_own_cases:
                org_user = candidate_user
                private_dc_ids = candidate_private_dc_ids
                break

        if org_user is None:
            raise ValueError("No ORG_USER found with cases in private data collections")

        # Find the first case type that has cases in a private data collection
        case_types: list[model.CaseType] = app.handle(
            command.CaseTypeCrudCommand(user=org_user, operation=CrudOperation.READ_ALL)
        )
        case_stats = app.handle(command.RetrieveCaseTypeStatsCommand(user=org_user))
        own_has_cases_ct_ids: set[UUID] = {
            x.case_type_id for x in case_stats if x.n_cases > 0
        }

        for own_case_type in case_types:
            assert own_case_type.id is not None
            if own_case_type.id not in own_has_cases_ct_ids:
                continue
            own_q_result: model.CaseQueryResult = app.handle(
                command.RetrieveCasesByQueryCommand(
                    user=org_user,
                    case_query=model.CaseQuery(case_type_id=own_case_type.id),
                )
            )
            candidate_ids: list[UUID] = own_q_result.case_ids[:20]
            if not candidate_ids:
                continue
            own_candidate_cases: list[model.Case] = app.handle(
                command.RetrieveCasesByIdCommand(
                    user=org_user,
                    case_type_id=own_case_type.id,
                    case_ids=candidate_ids,
                )
            )
            own_case_ids: list[UUID] = [
                c.id
                for c in own_candidate_cases
                if c.created_in_data_collection_id in private_dc_ids
                and c.id is not None
            ]
            if not own_case_ids:
                continue

            # Call RetrieveIsOwnCasesCommand: all own cases must be marked True
            is_own_map: dict[UUID, bool] = app.handle(
                command.RetrieveIsOwnCasesCommand(
                    user=org_user,
                    case_type_id=own_case_type.id,
                    case_ids=own_case_ids,
                )
            )

            assert set(is_own_map.keys()) == set(own_case_ids)
            assert all(is_own_map[cid] is True for cid in own_case_ids)

            # Test scenario: shared (non-own) cases should return False
            shared_case_ids: list[UUID] = [
                x.id
                for x in own_candidate_cases
                if x.created_in_data_collection_id not in private_dc_ids
                and x.id is not None
            ]
            if shared_case_ids:
                is_own_map_shared: dict[UUID, bool] = app.handle(
                    command.RetrieveIsOwnCasesCommand(
                        user=org_user,
                        case_type_id=own_case_type.id,
                        case_ids=shared_case_ids,
                    )
                )
                assert set(is_own_map_shared.keys()) == set(shared_case_ids)
                assert all(is_own_map_shared[cid] is False for cid in shared_case_ids)
            return

        raise ValueError(
            "No cases in a private data collection found for any case type"
        )

    def test_delete_all_operational_data(self, env: Env) -> None:
        """Delete operational content after all content scenarios have completed."""
        root_user = env.get_root_user()
        result = env.handle(
            command.DeleteAllOperationalDataCommand(user=root_user),
            use_endpoint=False,
        )

        assert result.success, {
            key: value[:300]
            for key, value in result.details.items()
            if isinstance(value, str)
        }
        assert set(result.details) == {
            model_class.ENTITY.name
            for model_class in command.DeleteAllOperationalDataCommand.SORTED_OPERATIONAL_DATA_MODEL_CLASSES
        }
        assert (
            env.handle(
                command.CaseCrudCommand(
                    user=root_user,
                    operation=CrudOperation.READ_ALL,
                ),
                use_endpoint=False,
            )
            == []
        )

        kept_crud_commands = [
            command.UserAccessCasePolicyCrudCommand,
            command.UserShareCasePolicyCrudCommand,
            command.CaseTypeSetCrudCommand,
            command.CaseTypeSetCategoryCrudCommand,
            command.ColSetCrudCommand,
        ]

        def read_kept_ids() -> list[set[UUID]]:
            return [
                {
                    x.id
                    for x in env.handle(
                        crud_command_class(
                            user=root_user, operation=CrudOperation.READ_ALL
                        ),
                        use_endpoint=False,
                    )
                }
                for crud_command_class in kept_crud_commands
            ]

        kept_ids_before = read_kept_ids()
        assert all(kept_ids_before)

        ref_result = env.handle(
            command.DeleteAllRefDataCommand(user=root_user),
            use_endpoint=False,
        )
        assert ref_result.success, {
            key: value[:300]
            for key, value in ref_result.details.items()
            if isinstance(value, str)
        }
        assert set(ref_result.details) == {
            model_class.ENTITY.name
            for model_class in command.DeleteAllRefDataCommand.SORTED_REF_DATA_MODEL_CLASSES
        }
        assert (
            env.handle(
                command.CaseTypeCrudCommand(
                    user=root_user,
                    operation=CrudOperation.READ_ALL,
                ),
                use_endpoint=False,
            )
            == []
        )
        # User policies and the sets they point at survive a reference data reset
        assert read_kept_ids() == kept_ids_before
