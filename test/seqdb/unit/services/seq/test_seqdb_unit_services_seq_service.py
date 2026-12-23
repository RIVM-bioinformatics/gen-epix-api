"""Unit tests for the sequence service."""

from collections.abc import Iterable
from typing import Self, cast
from uuid import UUID, uuid4

import pytest

from gen_epix.fastapp import CrudOperation
from gen_epix.seqdb.domain import command
from gen_epix.seqdb.domain.service import BaseSeqService
from gen_epix.seqdb.services.seq import service as seq_service_module
from gen_epix.seqdb.services.seq.service import SeqService
from test.util.mock_compat import Mock


class _RepositoryStub:
    def __init__(self, records: list[tuple[UUID, list[tuple[UUID, str]]]]) -> None:
        self.records = records

    def uow(self) -> Self:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def retrieve_seq_fasta(
        self,
        _uow: object,
        _seq_ids: list[UUID],
        _retrieve_ref_seqs: object,
    ) -> Iterable[tuple[UUID, list[tuple[UUID, str]]]]:
        return iter(self.records)


class _ServiceStub:
    def __init__(self, records: list[tuple[UUID, list[tuple[UUID, str]]]]) -> None:
        self.repository = _RepositoryStub(records)

    def retrieve_ref_seqs(
        self, _uow: object, _ref_seq_ids: list[UUID]
    ) -> dict[UUID, str]:
        raise AssertionError("Unexpected reference lookup")


def test_retrieve_seq_fasta_separates_wrapped_records() -> None:
    """Terminate each wrapped FASTA record before yielding the next header."""
    seq_id_one, contig_id_one = uuid4(), uuid4()
    seq_id_two, contig_id_two = uuid4(), uuid4()
    service = _ServiceStub(
        [
            (seq_id_one, [(contig_id_one, "acgt")]),
            (seq_id_two, [(contig_id_two, "tgca")]),
        ]
    )
    cmd = command.RetrieveSeqFastaCommand(seq_ids=[seq_id_one, seq_id_two])

    result = "".join(SeqService.retrieve_seq_fasta(cast(SeqService, service), cmd))

    assert result == (
        f">{seq_id_one}:{contig_id_one}\nacgt\n>{seq_id_two}:{contig_id_two}\ntgca\n"
    )


def test_retrieve_seq_fasta_wrap_zero_yields_unwrapped_records() -> None:
    seq_id, first_contig, second_contig = uuid4(), uuid4(), uuid4()
    service = _ServiceStub(
        [(seq_id, [(first_contig, "acgtac"), (second_contig, "tgcata")])]
    )
    cmd = command.RetrieveSeqFastaCommand(seq_ids=[seq_id], wrap=0)

    result = "".join(SeqService.retrieve_seq_fasta(cast(SeqService, service), cmd))

    assert result == (
        f">{seq_id}:{first_contig}\nacgtac\n>{seq_id}:{second_contig}\ntgcata\n"
    )


def test_retrieve_seq_fasta_wrap_splits_sequence_lines() -> None:
    seq_id, contig_id = uuid4(), uuid4()
    service = _ServiceStub([(seq_id, [(contig_id, "acgtac")])])
    cmd = command.RetrieveSeqFastaCommand(seq_ids=[seq_id], wrap=2)

    result = "".join(SeqService.retrieve_seq_fasta(cast(SeqService, service), cmd))

    assert result == f">{seq_id}:{contig_id}\nac\ngt\nac\n"


@pytest.mark.parametrize(
    "cmd, expected_field_names",
    [
        (
            command.SampleCrudCommand(user=None, operation=CrudOperation.READ_ALL),
            ["omopdb_specimen_trace", "casedb_case_trace"],
        ),
        (command.SeqCrudCommand(user=None, operation=CrudOperation.READ_ALL), None),
    ],
    ids=["sample", "other-model"],
)
def test_crud_repository_keeps_the_stored_traces_of_samples(
    monkeypatch: pytest.MonkeyPatch,
    cmd: command.CrudCommand,
    expected_field_names: list[str] | None,
) -> None:
    service = object.__new__(SeqService)
    keep_stored_traces = Mock()
    base_crud_repository = Mock(return_value="result")
    monkeypatch.setattr(seq_service_module, "keep_stored_traces", keep_stored_traces)
    monkeypatch.setattr(BaseSeqService, "crud_repository", base_crud_repository)
    uow = Mock()

    result = service.crud_repository(uow, cmd)

    assert result == "result"
    base_crud_repository.assert_called_once_with(uow, cmd, links=None)
    if expected_field_names is None:
        keep_stored_traces.assert_not_called()
    else:
        keep_stored_traces.assert_called_once_with(
            service, uow, cmd, expected_field_names
        )
