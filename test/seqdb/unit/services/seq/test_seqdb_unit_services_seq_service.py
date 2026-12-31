"""Unit tests for the sequence service."""

from collections.abc import Callable, Iterable
from typing import Self, cast
from uuid import UUID, uuid4

import pytest

from gen_epix.fastapp import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.service import BaseSeqService
from gen_epix.seqdb.services.seq import service as seq_service_module
from gen_epix.seqdb.services.seq.service import SeqService
from test.seqdb.seq_codec_test_support import encode_dna_compact, encode_jdna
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
    monkeypatch.setattr(
        seq_service_module.TracebackHandler,
        "keep_stored_traces",
        keep_stored_traces,
    )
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


@pytest.mark.parametrize(
    ("seq_format", "encode"),
    [
        (enum.SeqFormat.DNA_COMPACT_REF_BASED_B64, encode_dna_compact),
        (enum.SeqFormat.JDNA_REF_BASED_B64, encode_jdna),
    ],
)
def test_crud_rejects_reference_encoded_rna_before_writing(
    monkeypatch: pytest.MonkeyPatch,
    seq_format: enum.SeqFormat,
    encode: Callable[[list[str], str | None], list[str]],
) -> None:
    reference = "acgt"
    contig = model.Contig(seq=encode(["acgtu"], reference)[0], seq_format=seq_format)
    seq = model.Seq(sample_id=uuid4(), contigs=[contig])  # type: ignore[call-arg]
    cmd = command.SeqCrudCommand(
        user=None, operation=CrudOperation.CREATE_ONE, objs=seq
    )
    service = object.__new__(SeqService)
    reference_model = model.RefSeq(
        seq=reference, code="reference", name="reference", taxon_id=uuid4()
    )
    assert reference_model.id is not None
    repository = Mock()
    repository.read_ref_seq_dependencies.return_value = {
        reference_model.id: reference_model
    }
    service.repository = repository
    monkeypatch.setattr(
        SeqService,
        "retrieve_ref_seqs",
        lambda *_: {model.BaseSeq.get_seq_hash(reference): reference},
    )
    base_crud = Mock()
    monkeypatch.setattr(BaseSeqService, "crud_repository", base_crud)

    with pytest.raises(ValueError, match="invalid characters.*u"):
        service.crud_repository(Mock(), cmd)

    base_crud.assert_not_called()


def test_crud_validates_reference_chains_in_same_batch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = model.RefSeq(seq="A-CGT", code="root", name="root", taxon_id=uuid4())
    nested = model.RefSeq(
        seq=encode_jdna(["ACGTR"], "ACGT")[0],
        seq_format=enum.SeqFormat.JDNA_REF_BASED_B64,
        code="nested",
        name="nested",
        taxon_id=root.taxon_id,
    )
    cmd = command.RefSeqCrudCommand(
        user=None, operation=CrudOperation.CREATE_SOME, objs=[root, nested]
    )
    service = object.__new__(SeqService)
    monkeypatch.setattr(SeqService, "retrieve_ref_seqs", lambda *_: {})
    base_crud = Mock(return_value=[root, nested])
    monkeypatch.setattr(BaseSeqService, "crud_repository", base_crud)

    assert service.crud_repository(Mock(), cmd) == [root, nested]
    base_crud.assert_called_once()


def test_crud_rejects_reference_sequence_with_rna_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = "acgt"
    ref_seq = model.RefSeq(
        seq=encode_jdna(["acgtu"], reference)[0],
        seq_format=enum.SeqFormat.JDNA_REF_BASED_B64,
        code="nested",
        name="nested",
        taxon_id=uuid4(),
    )
    cmd = command.RefSeqCrudCommand(
        user=None, operation=CrudOperation.CREATE_ONE, objs=ref_seq
    )
    service = object.__new__(SeqService)
    reference_model = model.RefSeq(
        seq=reference, code="reference", name="reference", taxon_id=uuid4()
    )
    assert reference_model.id is not None
    repository = Mock()
    repository.read_ref_seq_dependencies.return_value = {
        reference_model.id: reference_model
    }
    service.repository = repository
    monkeypatch.setattr(
        SeqService,
        "retrieve_ref_seqs",
        lambda *_: {model.BaseSeq.get_seq_hash(reference): reference},
    )
    base_crud = Mock()
    monkeypatch.setattr(BaseSeqService, "crud_repository", base_crud)

    with pytest.raises(ValueError, match="invalid characters.*u"):
        service.crud_repository(Mock(), cmd)

    base_crud.assert_not_called()


def test_crud_rejects_reference_cycle_from_proposed_reference_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject an update that cycles through an already-stored reference."""
    taxon_id = uuid4()
    stored_root = model.RefSeq(seq="acgt", code="root", name="root", taxon_id=taxon_id)
    stored_nested = model.RefSeq(
        seq=encode_jdna(["acgg"], "acgt")[0],
        seq_format=enum.SeqFormat.JDNA_REF_BASED_B64,
        code="nested",
        name="nested",
        taxon_id=taxon_id,
    )
    proposed_root = model.RefSeq(
        id=stored_root.id,
        length=stored_root.length,
        seq=encode_jdna(["acgt"], "acgg")[0],
        seq_format=enum.SeqFormat.JDNA_REF_BASED_B64,
        code="root",
        name="root",
        taxon_id=taxon_id,
    )
    assert stored_root.id is not None
    assert stored_nested.id is not None
    cmd = command.RefSeqCrudCommand(
        user=None, operation=CrudOperation.UPDATE_ONE, objs=proposed_root
    )
    service = object.__new__(SeqService)
    repository = Mock()
    repository.read_ref_seq_dependencies.return_value = {
        stored_root.id: stored_root,
        stored_nested.id: stored_nested,
    }
    service.repository = repository
    base_crud = Mock()
    monkeypatch.setattr(BaseSeqService, "crud_repository", base_crud)

    with pytest.raises(ValueError, match="dependencies contain a cycle"):
        service.crud_repository(Mock(), cmd)

    base_crud.assert_not_called()
