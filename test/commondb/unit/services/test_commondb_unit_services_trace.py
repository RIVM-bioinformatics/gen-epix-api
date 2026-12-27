"""Unit tests for the shared trace-field behaviour."""

from datetime import date
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.command.trace import AddTracesCommand
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.services import trace
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.omopdb.domain import model as omopdb_model
from gen_epix.omopdb.domain.command import AddCohortTracesCommand, CohortCrudCommand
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
    """Verify expected behavior for read by ids reads in chunks and leaves out
    missing ids."""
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
    """Verify expected behavior for add traces reads in chunks."""
    monkeypatch.setattr(trace, "MAX_IDS_PER_READ", 2)
    ids = [uuid4() for _ in range(3)]
    service = _make_service(set(ids[:2]))
    case_id = uuid4()
    cmd = AddCohortTracesCommand(
        user=None,
        traces={x: {"casedb_case_trace": {case_id: NULL_ID}} for x in ids},
    )
    assert isinstance(cmd, AddTracesCommand)

    result = trace.add_traces(service, cmd)

    assert len(_read_filters(service)) == 2
    assert result.updated_ids == ids[:2]
    assert result.missing_ids == ids[2:]


def test_add_traces_in_uow_uses_given_uow_and_writes_only_changed_objects() -> None:
    """Verify expected behavior for add traces in uow uses given uow and writes only
    changed objects."""
    ids = [uuid4() for _ in range(3)]
    service = _make_service(set(ids[:2]))
    case_id = uuid4()
    uow = Mock()

    result = trace.add_traces_in_uow(
        service,
        uow,
        None,
        omopdb_model.Cohort,
        {x: {"casedb_case_trace": {case_id: NULL_ID}} for x in ids},
    )

    service.repository.uow.assert_not_called()
    assert all(call.args[0] is uow for call in service.repository.crud.call_args_list)
    update_call = service.repository.crud.call_args_list[-1]
    assert update_call.args[3] == CrudOperation.UPDATE_SOME
    assert [x.cohort_id for x in update_call.kwargs["objs"]] == ids[:2]
    assert result.updated_ids == ids[:2]
    assert result.missing_ids == ids[2:]


def _stored_cohort_service(stored: dict[UUID, dict[UUID, UUID]]) -> Mock:
    """A service whose repository returns cohorts with the given stored traces."""
    service = MagicMock()

    def crud(uow, user_id, model_class, operation, **kwargs):  # type: ignore[no-untyped-def]
        members = kwargs["filter"].members
        return [
            Mock(cohort_id=x, casedb_case_trace=dict(stored[x]))
            for x in members
            if x in stored
        ]

    service.repository.crud.side_effect = crud
    return service


def _cohort(cohort_id: UUID, trace_: dict[UUID, UUID]) -> omopdb_model.Cohort:
    return omopdb_model.Cohort(
        cohort_id=cohort_id,
        cohort_definition_id=uuid4(),
        subject_id=uuid4(),
        cohort_start_date=date(2026, 10, 1),
        cohort_end_date=date(2026, 10, 15),
        casedb_case_trace=trace_,
    )


@pytest.mark.parametrize(
    "operation", [CrudOperation.UPDATE_SOME, CrudOperation.UPSERT_SOME]
)
def test_keep_stored_traces_adds_incoming_entries_to_stored_ones(
    operation: CrudOperation,
) -> None:
    """Verify expected behavior for keep stored traces adds incoming entries to
    stored ones."""
    stored_id, new_id = uuid4(), uuid4()
    case_id1, case_id2, case_type_id1, case_type_id2 = (uuid4() for _ in range(4))
    service = _stored_cohort_service({stored_id: {case_id1: case_type_id1}})
    stored_cohort = _cohort(stored_id, {case_id2: case_type_id2})
    new_cohort = _cohort(new_id, {case_id2: case_type_id2})
    uow = Mock()
    cmd = CohortCrudCommand(
        user=None, operation=operation, objs=[stored_cohort, new_cohort]
    )

    trace.keep_stored_traces(service, uow, cmd, ["casedb_case_trace"])

    assert stored_cohort.casedb_case_trace == {
        case_id1: case_type_id1,
        case_id2: case_type_id2,
    }
    assert new_cohort.casedb_case_trace == {case_id2: case_type_id2}
    assert service.repository.crud.call_args.args[0] is uow


@pytest.mark.parametrize(
    "operation", [CrudOperation.CREATE_SOME, CrudOperation.DELETE_SOME]
)
def test_keep_stored_traces_leaves_other_operations_alone(
    operation: CrudOperation,
) -> None:
    """Verify expected behavior for keep stored traces leaves other operations alone."""
    service = _stored_cohort_service({})
    cohort_id = uuid4()
    is_delete = operation == CrudOperation.DELETE_SOME
    cmd = CohortCrudCommand(
        user=None,
        operation=operation,
        objs=None if is_delete else [_cohort(cohort_id, {})],
        obj_ids=[cohort_id] if is_delete else None,
    )

    trace.keep_stored_traces(service, Mock(), cmd, ["casedb_case_trace"])

    service.repository.crud.assert_not_called()
