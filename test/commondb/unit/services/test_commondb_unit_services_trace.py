"""Unit tests for the chunked reads of the shared trace-field behaviour."""

from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.command.trace import AddTracesCommand
from gen_epix.commondb.services import trace
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.omopdb.domain import model as omopdb_model
from gen_epix.omopdb.domain.command import AddCohortTracesCommand
from test.util.mock_compat import MagicMock, Mock


def _make_service(stored_ids: set[UUID]) -> Mock:
    """A service whose repository returns a Mock object per stored ID read."""
    service = MagicMock()

    def crud(uow, user_id, model_class, operation, **kwargs):  # type: ignore[no-untyped-def]
        if operation != CrudOperation.READ_ALL:
            return kwargs.get("objs")
        members = kwargs["filter"].members
        return [
            Mock(cohort_id=x, casedb_case_trace={}) for x in members if x in stored_ids
        ]

    service.repository.crud.side_effect = crud
    return service


def _read_filters(service: Mock) -> list[frozenset[UUID]]:
    return [
        call.kwargs["filter"].members
        for call in service.repository.crud.call_args_list
        if call.args[3] == CrudOperation.READ_ALL
    ]


def test_read_by_ids_reads_in_chunks_and_leaves_out_missing_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(trace, "MAX_IDS_PER_READ", 2)
    ids = [uuid4() for _ in range(5)]
    service = _make_service(set(ids[:4]))

    objs = trace.read_by_ids(service, Mock(), None, omopdb_model.Cohort, ids + ids[:1])

    assert {x.cohort_id for x in objs} == set(ids[:4])
    assert _read_filters(service) == [
        frozenset(ids[:2]),
        frozenset(ids[2:4]),
        frozenset(ids[4:]),
    ]


def test_add_traces_reads_in_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trace, "MAX_IDS_PER_READ", 2)
    ids = [uuid4() for _ in range(3)]
    service = _make_service(set(ids[:2]))
    case_id = uuid4()
    cmd = AddCohortTracesCommand(
        user=None,
        traces={x: {"casedb_case_trace": {case_id: None}} for x in ids},
    )
    assert isinstance(cmd, AddTracesCommand)

    result = trace.add_traces(service, cmd)

    assert len(_read_filters(service)) == 2
    assert result.updated_ids == ids[:2]
    assert result.missing_ids == ids[2:]


def test_add_traces_in_uow_uses_given_uow_and_writes_only_changed_objects() -> None:
    ids = [uuid4() for _ in range(3)]
    service = _make_service(set(ids[:2]))
    case_id = uuid4()
    uow = Mock()

    result = trace.add_traces_in_uow(
        service,
        uow,
        None,
        omopdb_model.Cohort,
        {x: {"casedb_case_trace": {case_id: None}} for x in ids},
    )

    service.repository.uow.assert_not_called()
    assert all(call.args[0] is uow for call in service.repository.crud.call_args_list)
    update_call = service.repository.crud.call_args_list[-1]
    assert update_call.args[3] == CrudOperation.UPDATE_SOME
    assert [x.cohort_id for x in update_call.kwargs["objs"]] == ids[:2]
    assert result.updated_ids == ids[:2]
    assert result.missing_ids == ids[2:]
