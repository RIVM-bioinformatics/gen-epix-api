"""Unit tests for the non-CRUD command handlers on CasedbClient.

Each test builds a real CasedbClient, mocks the underlying httpx client,
invokes the handler directly, and checks the HTTP call it makes (method,
URL, body) plus that the response is parsed into the right model. This
guards against route/model drift between the API and the Client handler.
"""

from __future__ import annotations

import base64
import datetime
import json
from typing import Any
from uuid import uuid4

import pytest

import gen_epix.fastapp.client as fastapp_client
from gen_epix.casedb.domain import command, enum, model
from gen_epix.casedb.services.client import CasedbClient
from gen_epix.filter.datetime_range import DatetimeRangeFilter
from gen_epix.seqdb.domain import enum as seqdb_enum
from gen_epix.seqdb.domain import model as seqdb_model
from test.util.mock_compat import MagicMock, Mock, patch


def test_delete_all_ref_data_route_and_timeout_are_registered() -> None:
    assert CasedbClient.ROUTE_MAP[command.DeleteAllRefDataCommand] == "/ref_data"
    assert CasedbClient.DEFAULT_HTTP_TIMEOUTS[command.DeleteAllRefDataCommand] == 300.0


def test_retrieve_ref_data_access_route_is_registered() -> None:
    assert (
        CasedbClient.ROUTE_MAP[command.RetrieveRefDataAccessCommand]
        == "/retrieve/ref_data_access"
    )


def _mock_response(json_data: Any, status_code: int = 200) -> Mock:
    response = Mock()
    response.status_code = status_code
    response.content = b"1"
    response.json.return_value = json_data
    response.raise_for_status.return_value = None
    return response


@pytest.fixture
def app() -> CasedbClient:
    return CasedbClient(host="example.org", port=8000)


@pytest.fixture
def mock_client() -> Any:
    with patch(f"{fastapp_client.__name__}.httpx.Client") as mock_client_class:
        client = MagicMock()
        client.__enter__.return_value = client
        client.__exit__.return_value = None
        mock_client_class.return_value = client
        yield client


class TestNonCrudHandlers:
    """Test the hand-written (non-CRUD) command handlers."""

    def test_update_case_created_in_data_collection(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_id = uuid4()
        data_collection_id = uuid4()
        cmd = command.UpdateCaseCreatedInDataCollectionCommand(
            user=None,
            case_ids=[case_id],
            target_created_in_data_collection_id=data_collection_id,
        )
        # The API returns a list of UUID strings for updated case IDs
        response_data = [str(case_id)]
        mock_client.request.return_value = _mock_response(response_data)

        result = app.update_case_created_in_data_collection(cmd)

        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.UpdateCaseCreatedInDataCollectionCommand]
        assert json_body == {
            "case_ids": [str(case_id)],
            "target_created_in_data_collection_id": str(data_collection_id),
        }
        assert result == [case_id]

    def test_case_type_set_case_type_update_association(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_set_id = uuid4()
        member = model.CaseTypeSetMember(
            case_type_set_id=case_type_set_id, case_type_id=uuid4()
        )
        cmd = command.CaseTypeSetCaseTypeUpdateAssociationCommand(
            user=None, obj_id1=case_type_set_id, association_objs=[member]
        )
        data = [json.loads(member.model_dump_json())]
        mock_client.request.return_value = _mock_response(data)
        result = app.case_type_set_case_type_update_association(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "PUT"
        route = app._routes[command.CaseTypeSetCaseTypeUpdateAssociationCommand]
        assert url == f"{route}/{case_type_set_id}/case_types"
        assert json_body == {
            "case_type_set_members": [json.loads(member.model_dump_json())]
        }
        assert result == [model.CaseTypeSetMember(**data[0])]

    def test_col_set_col_update_association(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        col_set_id = uuid4()
        member = model.ColSetMember(col_set_id=col_set_id, col_id=uuid4())
        cmd = command.ColSetColUpdateAssociationCommand(
            user=None, obj_id1=col_set_id, association_objs=[member]
        )
        data = [json.loads(member.model_dump_json())]
        mock_client.request.return_value = _mock_response(data)
        result = app.col_set_col_update_association(cmd)
        method, url = mock_client.request.call_args.args
        assert method == "PUT"
        route = app._routes[command.ColSetColUpdateAssociationCommand]
        assert url == f"{route}/{col_set_id}/cols"
        assert result == [model.ColSetMember(**data[0])]

    def test_retrieve_complete_case_type(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        data: dict[str, Any] = {
            "name": "CT",
            "user_id": None,
            "etiologies": {},
            "etiological_agents": {},
            "ref_dims": {},
            "ref_cols": {},
            "dims": {},
            "cols": {},
            "genetic_distance_protocols": {},
            "tree_algorithms": {},
            "case_type_access_abacs": {},
            "case_type_share_abacs": {},
            "case_date_dim_id": None,
        }
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_complete_case_type(
            command.RetrieveCompleteCaseTypeCommand(
                user=None, case_type_id=case_type_id
            )
        )
        method, url = mock_client.request.call_args.args
        params = mock_client.request.call_args.kwargs["params"]
        assert method == "GET"
        assert url == app._routes[command.RetrieveCompleteCaseTypeCommand]
        assert params == {"case_type_id": str(case_type_id)}
        assert result == model.CompleteCaseType(**data)

    def test_retrieve_ref_data_access(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        user_id = uuid4()
        data: dict[str, Any] = {
            "user_id": str(user_id),
            "is_full_access": False,
        }
        mock_client.request.return_value = _mock_response(data)

        result = app.retrieve_ref_data_access(
            command.RetrieveRefDataAccessCommand(user=None)
        )

        method, url = mock_client.request.call_args.args
        assert method == "GET"
        assert url == app._routes[command.RetrieveRefDataAccessCommand]
        assert result == model.RefDataAccess(**data)

    def test_retrieve_case_omopdb_cohort_traces_by_case_type(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        case_id = uuid4()
        cohort_id = uuid4()
        cohort_definition_id = uuid4()
        cmd = command.RetrieveCaseOmopdbCohortTracesByCaseTypeCommand(
            user=None, case_type_id=case_type_id, include_missing=True
        )
        data: list[dict[str, Any]] = [
            {
                "case_id": str(case_id),
                "cohort_id": str(cohort_id),
                "cohort_definition_id": str(cohort_definition_id),
            }
        ]
        mock_client.request.return_value = _mock_response(data)

        result = app.retrieve_case_omopdb_cohort_traces_by_case_type(cmd)

        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert (
            url == app._routes[command.RetrieveCaseOmopdbCohortTracesByCaseTypeCommand]
        )
        assert json_body == {
            "case_type_id": str(case_type_id),
            "include_missing": True,
        }
        assert result == [model.CaseOmopdbCohortTrace(**data[0])]

    def test_create_case_set(self, app: CasedbClient, mock_client: Any) -> None:
        case_set = model.CaseSet(
            case_type_id=uuid4(),
            created_in_data_collection_id=uuid4(),
            name="Set 1",
            code="S1",
            description="desc",
            case_set_category_id=uuid4(),
            case_set_status_id=uuid4(),
        )
        data_collection_ids = {uuid4()}
        case_ids = {uuid4()}
        cmd = command.CreateCaseSetCommand(
            user=None,
            case_set=case_set,
            data_collection_ids=data_collection_ids,
            case_ids=case_ids,
        )
        data = json.loads(case_set.model_dump_json())
        mock_client.request.return_value = _mock_response(data)
        result = app.create_case_set(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.CreateCaseSetCommand]
        assert json_body["case_set"] == json.loads(case_set.model_dump_json())
        assert set(json_body["data_collection_ids"]) == {
            str(x) for x in data_collection_ids
        }
        assert set(json_body["case_ids"]) == {str(x) for x in case_ids}
        assert result == model.CaseSet(**data)

    def test_retrieve_case_stats_by_case_type(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        cmd = command.RetrieveCaseTypeStatsCommand(
            user=None, case_type_ids={case_type_id}
        )
        data = [{"case_type_id": str(case_type_id)}]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_case_type_stats(cmd)
        method, url = mock_client.request.call_args.args
        assert method == "POST"
        assert url == app._routes[command.RetrieveCaseTypeStatsCommand]
        assert result == [model.CaseStats(**data[0])]

    def test_retrieve_case_stats_by_case_set(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_set_id = uuid4()
        case_type_id = uuid4()
        cmd = command.RetrieveCaseSetStatsCommand(user=None, case_set_ids={case_set_id})
        data = [{"case_set_id": str(case_set_id), "case_type_id": str(case_type_id)}]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_case_set_stats(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        base_route = app._routes[command.RetrieveCaseSetStatsCommand]
        assert url == base_route
        assert json_body == {
            "case_set_ids": [str(case_set_id)],
            "datetime_range_filter": None,
        }
        assert result == [model.CaseStats(**data[0])]

    def test_retrieve_case_stats_by_case_set_forwards_datetime_filter(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_set_id = uuid4()
        datetime_range_filter = DatetimeRangeFilter(
            lower_bound=datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC),
            upper_bound=datetime.datetime(2024, 2, 1, tzinfo=datetime.UTC),
        )
        cmd = command.RetrieveCaseSetStatsCommand(
            user=None,
            case_set_ids={case_set_id},
            datetime_range_filter=datetime_range_filter,
        )
        data: list[dict[str, str]] = []
        mock_client.request.return_value = _mock_response(data)

        result = app.retrieve_case_set_stats(cmd)

        json_body = mock_client.request.call_args.kwargs["json"]
        assert json_body == {
            "case_set_ids": [str(case_set_id)],
            "datetime_range_filter": json.loads(
                datetime_range_filter.model_dump_json()
            ),
        }
        assert result == []

    def test_retrieve_cases_by_id(self, app: CasedbClient, mock_client: Any) -> None:
        case_type_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveCasesByIdCommand(
            user=None, case_type_id=case_type_id, case_ids=[case_id]
        )
        data = [
            {
                "case_type_id": str(case_type_id),
                "created_in_data_collection_id": str(uuid4()),
                "timed_at": "2024-01-01T00:00:00Z",
                "content": {},
            }
        ]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_cases_by_id(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveCasesByIdCommand]
        assert json_body == {
            "case_type_id": str(case_type_id),
            "case_ids": [str(case_id)],
        }
        assert result == [model.Case(**data[0])]

    def test_retrieve_case_rights(self, app: CasedbClient, mock_client: Any) -> None:
        case_type_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveCaseRightsCommand(
            user=None, case_type_id=case_type_id, case_ids=[case_id]
        )
        data = [
            {
                "created_in_data_collection_id": str(uuid4()),
                "case_type_id": str(case_type_id),
                "data_collection_ids": [],
                "is_full_access": True,
                "add_data_collection_ids": [],
                "remove_data_collection_ids": [],
                "can_delete": True,
                "shared_in_data_collection_ids": [],
                "case_id": str(case_id),
                "read_col_ids": [],
                "write_col_ids": [],
            }
        ]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_case_rights(cmd)
        method, url = mock_client.request.call_args.args
        assert method == "POST"
        assert url == app._routes[command.RetrieveCaseRightsCommand]
        assert result == [model.CaseRights(**data[0])]

    def test_retrieve_case_set_rights(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_set_id = uuid4()
        cmd = command.RetrieveCaseSetRightsCommand(
            user=None, case_set_ids=[case_set_id]
        )
        data = [
            {
                "created_in_data_collection_id": str(uuid4()),
                "case_type_id": str(uuid4()),
                "data_collection_ids": [],
                "is_full_access": True,
                "add_data_collection_ids": [],
                "remove_data_collection_ids": [],
                "can_delete": True,
                "shared_in_data_collection_ids": [],
                "case_set_id": str(case_set_id),
                "read_case_set": True,
                "write_case_set": True,
            }
        ]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_case_set_rights(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveCaseSetRightsCommand]
        assert json_body == [str(case_set_id)]
        assert result == [model.CaseSetRights(**data[0])]

    def test_retrieve_phylogenetic_tree_by_cases(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        genetic_distance_col_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrievePhylogeneticTreeByCasesCommand(
            user=None,
            case_type_id=case_type_id,
            tree_algorithm=enum.TreeAlgorithmType.UPGMA,
            allowed_qc_results=set(),
            genetic_distance_col_id=genetic_distance_col_id,
            case_ids=[case_id],
        )
        data = {"tree_algorithm_code": "UPGMA", "newick_repr": "(a,b);"}
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_phylogenetic_tree_by_cases(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrievePhylogeneticTreeByCasesCommand]
        assert json_body == {
            "case_type_id": str(case_type_id),
            "genetic_distance_col_id": str(genetic_distance_col_id),
            "tree_algorithm_code": "UPGMA",
            "allowed_qc_results": [],
            "case_ids": [str(case_id)],
        }
        assert result == model.PhylogeneticTree(**data)

    def test_retrieve_cases_by_query(self, app: CasedbClient, mock_client: Any) -> None:
        case_query = model.CaseQuery(case_type_id=uuid4())
        case_ids = [uuid4(), uuid4()]
        cmd = command.RetrieveCasesByQueryCommand(user=None, case_query=case_query)
        data: dict[str, Any] = {
            "case_query": json.loads(case_query.model_dump_json()),
            "case_ids": [str(case_id) for case_id in case_ids],
            "is_max_results_exceeded": False,
        }
        mock_client.request.return_value = _mock_response(data)

        result = app.retrieve_cases_by_query(cmd)

        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveCasesByQueryCommand]
        assert json_body == json.loads(case_query.model_dump_json())
        assert result == model.CaseQueryResult(**data)

    def test_upload_cases(self, app: CasedbClient, mock_client: Any) -> None:
        case_type_id = uuid4()
        created_in_data_collection_id = uuid4()
        case_batch = model.CaseBatchForUpload(cases=[])
        cmd = command.UploadCasesCommand(
            user=None,
            case_type_id=case_type_id,
            default_created_in_data_collection_id=created_in_data_collection_id,
            case_batch=case_batch,
        )
        batch_id = uuid4()
        data: dict[str, Any] = {"batch_id": str(batch_id), "cases": []}
        mock_client.request.return_value = _mock_response(data)

        result = app.upload_cases(cmd)

        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.UploadCasesCommand]
        assert json_body == cmd.model_dump(mode="json", exclude={"user"})
        assert result.batch_id == batch_id
        assert result.cases == []

    def test_local_tree_from_case_rows(self) -> None:
        """Preserve case order, isolated leaves and profile exclusions without HTTP."""
        first, excluded, last, missing = [uuid4() for _ in range(4)]
        profiles = [uuid4() for _ in range(3)]
        rows = [
            model.CaseSeqDistance(id=last, seq_profile_id=profiles[2], distances={}),
            model.CaseSeqDistance(id=missing, distances={}),
            model.CaseSeqDistance(
                id=first, seq_profile_id=profiles[0], distances={last: 3, excluded: 1}
            ),
            model.CaseSeqDistance(
                id=excluded,
                seq_profile_id=profiles[1],
                is_qc_excluded=True,
                distances={},
            ),
        ]
        tree_id = uuid4()
        tree = CasedbClient.calculate_phylogenetic_tree_locally(
            rows,
            10,
            enum.TreeAlgorithmType.SLINK,
            tree_id=tree_id,
        )
        assert tree.id == tree_id
        assert tree.tree_algorithm_code == enum.TreeAlgorithmType.SLINK
        assert tree.leaf_ids == [last, first]
        assert tree.profile_ids == [profiles[2], profiles[0]]
        assert tree.qc_excluded_profile_ids == [profiles[1]]
        assert tree.newick_repr == f"({first}:3.00,{last}:3.00);"
        assert rows[2].distances == {last: 3, excluded: 1}

        with pytest.raises(ValueError, match="unique"):
            CasedbClient.calculate_phylogenetic_tree_locally(
                case_seq_distances=[rows[0], rows[0]],
                max_stored_distance=10,
                tree_algorithm=enum.TreeAlgorithmType.SLINK,
            )

    def test_retrieve_seq_distances_by_cases(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        genetic_distance_col_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveSeqDistancesByCasesCommand(
            user=None,
            case_type_id=case_type_id,
            case_ids=[case_id],
            genetic_distance_col_id=genetic_distance_col_id,
            filter_other_cases=False,
            allowed_qc_results={seqdb_enum.QualityControlResult.PASS},
        )
        distance = model.CaseSeqDistance(
            id=case_id,
            distances={uuid4(): 1.5},
        )
        mock_client.request.return_value = _mock_response(
            [json.loads(distance.model_dump_json())]
        )

        result = app.retrieve_seq_distances_by_cases(cmd)

        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveSeqDistancesByCasesCommand]
        assert json_body == {
            "case_type_id": str(case_type_id),
            "genetic_distance_col_id": str(genetic_distance_col_id),
            "case_ids": [str(case_id)],
            "filter_other_cases": False,
            "allowed_qc_results": [seqdb_enum.QualityControlResult.PASS.value],
        }
        assert result == [distance]

    def test_retrieve_similar_cases(self, app: CasedbClient, mock_client: Any) -> None:
        case_type_id = uuid4()
        genetic_distance_col_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveSimilarCasesCommand(
            user=None,
            case_type_id=case_type_id,
            max_distance=1.5,
            genetic_distance_col_id=genetic_distance_col_id,
            case_ids=[case_id],
        )
        data = {"cases": [{"id": str(uuid4()), "timed_at": "2024-01-01T00:00:00Z"}]}
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_similar_cases(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveSimilarCasesCommand]
        assert json_body == {
            "case_type_id": str(case_type_id),
            "case_ids": [str(case_id)],
            "genetic_distance_col_id": str(genetic_distance_col_id),
            "max_distance": 1.5,
        }
        assert result == command.RetrieveSimilarCasesReturnValue(**data)

    def test_retrieve_genetic_sequence_fasta_by_case(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_type_id = uuid4()
        genetic_sequence_col_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveGeneticSequenceFastaByCaseCommand(
            user=None,
            case_type_id=case_type_id,
            genetic_sequence_col_id=genetic_sequence_col_id,
            case_ids=[case_id],
        )
        stream_response = MagicMock()
        stream_response.raise_for_status.return_value = None
        stream_response.iter_bytes.return_value = [b">seq1\n", b"ACGT\n"]
        mock_client.stream.return_value.__enter__.return_value = stream_response
        mock_client.stream.return_value.__exit__.return_value = None

        result = list(app.retrieve_genetic_sequence_fasta_by_case(cmd))

        assert result == [">seq1\n", "ACGT\n"]
        call_args = mock_client.stream.call_args
        assert call_args.args[0] == "POST"
        assert (
            call_args.args[1]
            == app._routes[command.RetrieveGeneticSequenceFastaByCaseCommand]
        )
        form_data = call_args.kwargs["data"]
        assert form_data["case_type_id"] == str(case_type_id)
        assert form_data["genetic_sequence_col_id"] == str(genetic_sequence_col_id)
        assert form_data["case_ids"] == [str(case_id)]

    def test_create_file_for_read_set(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        case_id = uuid4()
        col_id = uuid4()
        file_id = uuid4()
        cmd = command.CreateFileForReadSetCommand(
            user=None,
            case_id=case_id,
            col_id=col_id,
            file_content=b"raw-bytes",
            is_fwd=True,
            file_format=seqdb_enum.ReadsFileFormat.FASTQ,
            file_compression=seqdb_enum.FileCompression.GZIP,
        )
        mock_client.request.return_value = _mock_response(str(file_id))
        result = app.create_file_for_read_set(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        route = app._routes[command.CreateFileForReadSetCommand]
        assert url == f"{route}/{case_id}/{col_id}"
        assert json_body["file_content"] == base64.b64encode(b"raw-bytes").decode()
        assert json_body["is_fwd"] is True
        assert json_body["file_format"] == cmd.file_format
        assert json_body["file_compression"] == cmd.file_compression
        assert result == file_id

    def test_create_file_for_seq(self, app: CasedbClient, mock_client: Any) -> None:
        case_id = uuid4()
        col_id = uuid4()
        file_id = uuid4()
        cmd = command.CreateFileForSeqCommand(
            user=None,
            case_id=case_id,
            col_id=col_id,
            file_content=b"raw-bytes",
            file_format=seqdb_enum.SeqFileFormat.FASTA,
            file_compression=seqdb_enum.FileCompression.GZIP,
        )
        mock_client.request.return_value = _mock_response(str(file_id))
        result = app.create_file_for_seq(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        route = app._routes[command.CreateFileForSeqCommand]
        assert url == f"{route}/{case_id}/{col_id}"
        assert json_body["file_content"] == base64.b64encode(b"raw-bytes").decode()
        assert json_body["file_format"] == cmd.file_format
        assert json_body["file_compression"] == cmd.file_compression
        assert result == file_id

    def test_retrieve_protocols_sequencing(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        cmd = command.RetrieveProtocolsCommand(
            user=None, protocol_type=seqdb_enum.ProtocolType.SEQUENCING
        )
        data = [{"code": "P1", "protocol_type": "SEQUENCING"}]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_protocols(cmd)
        method, url = mock_client.request.call_args.args
        assert method == "GET"
        assert url == app._routes[command.RetrieveProtocolsCommand]
        assert result == [seqdb_model.Protocol(**data[0])]

    def test_retrieve_protocols_assembly(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        cmd = command.RetrieveProtocolsCommand(
            user=None, protocol_type=seqdb_enum.ProtocolType.ASSEMBLY
        )
        data = [{"code": "P2", "protocol_type": "ASSEMBLY"}]
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_protocols(cmd)
        method, url = mock_client.request.call_args.args
        base_route = app._routes[command.RetrieveProtocolsCommand]
        assert method == "GET"
        assert url == base_route.replace(
            "/retrieve/sequencing_protocols", "/retrieve/assembly_protocols"
        )
        assert result == [seqdb_model.Protocol(**data[0])]

    def test_retrieve_is_own_cases(self, app: CasedbClient, mock_client: Any) -> None:
        case_type_id = uuid4()
        case_id = uuid4()
        cmd = command.RetrieveIsOwnCasesCommand(
            user=None, case_type_id=case_type_id, case_ids=[case_id]
        )
        data = {str(case_id): True}
        mock_client.request.return_value = _mock_response(data)
        result = app.retrieve_is_own_cases(cmd)
        method, url = mock_client.request.call_args.args
        json_body = mock_client.request.call_args.kwargs["json"]
        assert method == "POST"
        assert url == app._routes[command.RetrieveIsOwnCasesCommand]
        assert json_body == {
            "case_type_id": str(case_type_id),
            "case_ids": [str(case_id)],
        }
        assert result == {case_id: True}

    def test_disease_etiological_agent_update_association(
        self, app: CasedbClient, mock_client: Any
    ) -> None:
        disease_id = uuid4()
        etiology = model.Etiology(disease_id=disease_id, etiological_agent_id=uuid4())
        cmd = command.DiseaseEtiologicalAgentUpdateAssociationCommand(
            user=None, obj_id1=disease_id, association_objs=[etiology]
        )
        data = [json.loads(etiology.model_dump_json())]
        mock_client.request.return_value = _mock_response(data)
        result = app.disease_etiological_agent_update_association(cmd)
        method, url = mock_client.request.call_args.args
        assert method == "PUT"
        route = app._routes[command.DiseaseEtiologicalAgentUpdateAssociationCommand]
        assert url == f"{route}/{disease_id}/etiological_agents"
        assert result == [model.Etiology(**data[0])]
