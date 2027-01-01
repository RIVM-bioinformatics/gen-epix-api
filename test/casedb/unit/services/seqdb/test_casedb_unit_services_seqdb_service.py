"""Unit tests for casedb's seqdb service composition."""

from uuid import uuid4

import pytest

from gen_epix.casedb.domain import command, enum
from gen_epix.casedb.services.seqdb import service
from gen_epix.casedb.services.seqdb.service import SeqdbService
from gen_epix.fastapp import exc
from gen_epix.seqdb.domain import command as seqdb_command
from gen_epix.seqdb.domain import enum as seqdb_enum
from gen_epix.seqdb.domain import model as seqdb_model
from test.util.mock_compat import Mock, patch


def test_lowercase_client_type_is_rejected() -> None:
    """Reject lowercase setup values before constructing dependencies."""
    with pytest.raises(exc.InitializationServiceError, match="in uppercase"):
        SeqdbService(Mock(), "none")


def test_none_client_type_uses_no_app_composer() -> None:
    """Use the exception-raising composer for the NONE setup mode."""
    with (
        patch.object(service.BaseSeqdbService, "__init__", return_value=None),
        patch.object(
            service.SeqdbClient,
            "create_local_or_remote",
            return_value=(Mock(), None),
        ) as create_client,
    ):
        SeqdbService(Mock(), "NONE")

    assert (
        create_client.call_args.kwargs["app_composer_class"]
        is service.SeqdbNoAppComposer
    )


def test_tree_keeps_excluded_profile_ids_distinct_from_case_ids() -> None:
    """QC exclusions remain profile IDs even when case IDs label the leaves."""
    profile, excluded, case_id = uuid4(), uuid4(), uuid4()
    cmd = command.RetrievePhylogeneticTreeByProfilesCommand(
        tree_algorithm_code=enum.TreeAlgorithmType.SLINK,
        seqdb_protocol_id=uuid4(),
        profile_ids=[profile, excluded],
    )
    service_mock = Mock(spec=SeqdbService)
    service_mock.seqdb_user = None
    service_mock.seqdb_app.handle.return_value = seqdb_model.PhylogeneticTree(
        tree_algorithm=seqdb_enum.TreeAlgorithm.SLINK,
        protocol_id=cmd.seqdb_protocol_id,
        profile_ids=[profile],
        qc_excluded_profile_ids=[excluded],
        leaf_names=[str(case_id)],
        newick_repr=f"({case_id});",
    )
    result = SeqdbService.retrieve_phylogenetic_tree(service_mock, cmd)
    assert result is not None
    assert result.leaf_ids == [case_id]
    assert result.profile_ids == [profile]
    assert result.model_dump(mode="json")["qc_excluded_profile_ids"] == [str(excluded)]


def test_retrieve_seq_distances_uses_functional_user() -> None:
    seqdb_user = seqdb_model.User(
        id=uuid4(),
        key="functional",
        email="functional@example.com",
        name="functional",
        organization_id=uuid4(),
        roles={seqdb_enum.Role.ORG_USER.value},
    )
    service_mock = Mock(spec=SeqdbService)
    service_mock.seqdb_user = seqdb_user
    result = [Mock(spec=seqdb_model.FilteredSeqDistance)]
    service_mock.seqdb_app.handle.return_value = result
    cmd = seqdb_command.RetrieveSeqDistancesBySeqProfilesCommand(
        user=None,
        seq_profile_ids=[uuid4()],
        protocol_id=uuid4(),
    )

    retrieved_distances = SeqdbService.retrieve_seq_distances_by_seq_profiles(
        service_mock, cmd
    )

    assert retrieved_distances is result
    forwarded_cmd = service_mock.seqdb_app.handle.call_args.args[0]
    assert forwarded_cmd.user is seqdb_user
    assert forwarded_cmd.seq_profile_ids == cmd.seq_profile_ids
    assert forwarded_cmd.protocol_id == cmd.protocol_id


def test_add_sample_traces_uses_functional_user_and_restores_user() -> None:
    seqdb_user = Mock()
    service_mock = Mock(spec=SeqdbService)
    service_mock.seqdb_user = seqdb_user
    result = seqdb_model.TraceUpdateResult(updated_ids=[uuid4()])
    users_seen = []
    service_mock.seqdb_app.handle.side_effect = lambda x: (
        users_seen.append(x.user) or result
    )
    sample_id = uuid4()
    cmd = seqdb_command.AddSampleTracesCommand(
        user=None, traces={sample_id: {"casedb_case_trace": {uuid4(): uuid4()}}}
    )

    actual = SeqdbService.add_sample_traces(service_mock, cmd)

    assert actual is result
    assert users_seen == [seqdb_user]
    assert cmd.user is None
