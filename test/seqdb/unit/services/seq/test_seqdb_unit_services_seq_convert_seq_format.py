"""Test conversion of stored sequence representations."""

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.services.seq.convert_seq_format import (
    seq_service_convert_seq_format,
)
from gen_epix.util import encode_ascii_as_gzip_base64
from test.seqdb.seq_codec_test_support import encode_dna_compact


class TrackingUnitOfWork(BaseUnitOfWork):
    """Track the transaction outcome for the conversion service test."""

    def __init__(self) -> None:
        super().__init__()
        self.commits = 0
        self.rollbacks = 0

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1


class SequenceRepository:
    """Provide the generic CRUD operations used by the conversion service."""

    def __init__(self, seqs: Iterable[model.Seq]) -> None:
        self.seqs = {seq.id: seq for seq in seqs}
        self.uow_instance = TrackingUnitOfWork()
        self.update_called = False

    def uow(self) -> TrackingUnitOfWork:
        return self.uow_instance

    def crud(
        self,
        uow: BaseUnitOfWork,
        user_id: Any,
        model_class: type[model.Model],
        operation: CrudOperation,
        objs: Iterable[model.Model] | None = None,
        obj_ids: Iterable[UUID] | None = None,
        return_id: bool = False,
        **kwargs: Any,
    ) -> Any:
        assert model_class is model.Seq
        if operation == CrudOperation.READ_SOME:
            assert obj_ids is not None
            return [self.seqs[seq_id].model_copy() for seq_id in obj_ids]
        if operation == CrudOperation.UPDATE_SOME:
            assert objs is not None
            self.update_called = True
            updated = list(objs)
            for seq in updated:
                assert seq.id is not None
                self.seqs[seq.id] = seq  # type: ignore[assignment]
            return [seq.id for seq in updated] if return_id else updated
        raise AssertionError(f"Unexpected operation: {operation}")


def create_seq(sequence: str, seq_format: enum.SeqFormat) -> model.Seq:
    """Create a sequence aggregate containing one contig."""
    if seq_format == enum.SeqFormat.DNA_COMPACT_B64:
        content = encode_dna_compact([sequence])[0]
    elif seq_format in enum.SeqFormatSet.GZIP_BASE64.value:
        content = encode_ascii_as_gzip_base64(sequence)
    else:
        content = sequence
    return model.Seq(  # type: ignore[call-arg]
        id=uuid4(),
        sample_id=uuid4(),
        code=f"seq-{uuid4()}",
        contigs=[
            model.Contig(
                seq=content,
                seq_format=seq_format,
            )
        ],
    )


@pytest.mark.parametrize(
    ("from_format", "to_format"),
    [
        (enum.SeqFormat.STR_DNA, enum.SeqFormat.STR_DNA_GZB64),
        (enum.SeqFormat.STR_DNA_GZB64, enum.SeqFormat.STR_DNA),
        (enum.SeqFormat.STR_DNA_INCL_GAP, enum.SeqFormat.STR_DNA_INCL_GAP_GZB64),
        (enum.SeqFormat.STR_DNA_INCL_GAP_GZB64, enum.SeqFormat.STR_DNA_INCL_GAP),
        (enum.SeqFormat.STR_DNA_INCL_GAP, enum.SeqFormat.DNA_COMPACT_B64),
        (enum.SeqFormat.STR_DNA, enum.SeqFormat.DNA_COMPACT_B64),
        (enum.SeqFormat.STR_DNA_GZB64, enum.SeqFormat.DNA_COMPACT_B64),
        (enum.SeqFormat.DNA_COMPACT_B64, enum.SeqFormat.STR_DNA),
        (enum.SeqFormat.DNA_COMPACT_B64, enum.SeqFormat.STR_DNA_GZB64),
    ],
)
def test_convert_seq_format_all_supported_directions(
    from_format: enum.SeqFormat, to_format: enum.SeqFormat
) -> None:
    """Convert each supported direction without changing sequence identity."""
    sequence = "ACGTURYSWKMBDHVN"
    if from_format in {
        enum.SeqFormat.STR_DNA_INCL_GAP,
        enum.SeqFormat.STR_DNA_INCL_GAP_GZB64,
    }:
        sequence = "AT-CGATCG"
    seq = create_seq(sequence, from_format)
    assert seq.id is not None
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id], from_format=from_format, to_format=to_format
    )

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == [seq.id]
    converted = repository.seqs[seq.id]
    assert converted.contigs[0].seq_format == to_format
    assert converted.contigs[0].get_nucleotide_seq() == sequence.lower().replace(
        "-", ""
    )
    assert converted.contigs[0].id == seq.contigs[0].id
    assert repository.uow_instance.commits == 1
    assert repository.uow_instance.rollbacks == 0


def test_convert_seq_format_same_format_no_op() -> None:
    """Same format conversion returns seq_ids without modification."""
    sequence = "ATCGATCG"
    seq = create_seq(sequence, enum.SeqFormat.STR_DNA)
    assert seq.id is not None
    original_seq = seq.model_copy(deep=True)
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id],
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA,
    )

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == [seq.id]
    assert repository.seqs[seq.id] == original_seq  # Unchanged
    assert repository.uow_instance.commits == 0  # No database write


def test_convert_seq_format_empty_ids_no_op() -> None:
    """Empty seq_ids list returns empty list without database access."""
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[],
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA_GZB64,
    )
    repository = SequenceRepository([])

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == []
    assert repository.uow_instance.commits == 0


@pytest.mark.parametrize(
    "ref_format",
    [enum.SeqFormat.DNA_COMPACT_REF_BASED_B64, enum.SeqFormat.JDNA_REF_BASED_B64],
)
def test_convert_seq_format_references_and_reencoding(
    ref_format: enum.SeqFormat,
) -> None:
    seq = create_seq("ACGTURYN", enum.SeqFormat.STR_DNA)
    assert seq.id is not None
    repository = SequenceRepository([seq])
    first_ref, second_ref = "acgturys", "tttturyn"
    first_id = model.BaseSeq.get_seq_hash(first_ref)
    second_id = model.BaseSeq.get_seq_hash(second_ref)
    references = {first_id: first_ref, second_id: second_ref}
    service = SimpleNamespace(
        repository=repository,
        retrieve_ref_seqs=lambda _uow, ids: {key: references[key] for key in ids},
    )

    for source, target, target_ref in [
        (enum.SeqFormat.STR_DNA, ref_format, first_id),
        (ref_format, ref_format, second_id),
        (ref_format, enum.SeqFormat.STR_DNA, None),
    ]:
        cmd = command.ConvertSeqFormatCommand(
            seq_ids=[seq.id],
            from_format=source,
            to_format=target,
            to_ref_seq_id=target_ref,
        )
        assert seq_service_convert_seq_format(service, cmd) == [seq.id]
        contig = repository.seqs[seq.id].contigs[0]
        assert contig.get_ref_seq_id() == target_ref
        assert contig.get_nucleotide_seq(references.get(target_ref)) == "acgturyn"


def test_convert_seq_format_validates_batch_before_updating() -> None:
    """Leave all records unchanged when one requested contig has the wrong format."""
    first = create_seq("ATCG", enum.SeqFormat.STR_DNA)
    second = create_seq("ATCG", enum.SeqFormat.STR_DNA_GZB64)
    repository = SequenceRepository([first, second])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[first.id, second.id],  # type: ignore[list-item]
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA_GZB64,
    )

    with pytest.raises(ValueError, match="expected 2"):
        seq_service_convert_seq_format(
            SimpleNamespace(repository=repository),
            command_,  # type: ignore[arg-type]
        )  # type: ignore[arg-type]

    assert not repository.update_called
    assert first.id is not None
    assert second.id is not None
    assert repository.seqs[first.id].contigs[0].seq_format == enum.SeqFormat.STR_DNA
    assert (
        repository.seqs[second.id].contigs[0].seq_format == enum.SeqFormat.STR_DNA_GZB64
    )
    assert repository.uow_instance.commits == 0
    assert repository.uow_instance.rollbacks == 1


def test_convert_seq_format_does_not_mutate_stored_contigs_on_decode_failure() -> None:
    first = create_seq("ACGTU", enum.SeqFormat.DNA_COMPACT_B64)
    second = create_seq("TGCA", enum.SeqFormat.DNA_COMPACT_B64)
    second.contigs[0].seq = "invalid!"
    original = first.contigs[0].seq
    repository = SequenceRepository([first, second])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[first.id, second.id],  # type: ignore[list-item]
        from_format=enum.SeqFormat.DNA_COMPACT_B64,
        to_format=enum.SeqFormat.STR_DNA,
    )

    with pytest.raises(ValueError):
        seq_service_convert_seq_format(
            SimpleNamespace(repository=repository),
            command_,  # type: ignore[arg-type]
        )

    assert first.contigs[0].seq == original
    assert first.contigs[0].seq_format == enum.SeqFormat.DNA_COMPACT_B64
    assert not repository.update_called
    assert repository.uow_instance.rollbacks == 1


def test_convert_seq_format_multiple_sequences() -> None:
    """Convert multiple sequences in a single batch operation."""
    seqs = [
        create_seq("ATCG", enum.SeqFormat.STR_DNA),
        create_seq("GCTA", enum.SeqFormat.STR_DNA),
        create_seq("TTAA", enum.SeqFormat.STR_DNA),
    ]
    seq_ids = [seq.id for seq in seqs]
    repository = SequenceRepository(seqs)
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=seq_ids,  # type: ignore[arg-type]
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA_GZB64,
    )

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == seq_ids
    for seq_id in seq_ids:
        assert (
            repository.seqs[seq_id].contigs[0].seq_format
            == enum.SeqFormat.STR_DNA_GZB64
        )
    assert repository.uow_instance.commits == 1


def test_convert_seq_format_preserves_contig_identity() -> None:
    """Conversion preserves contig ID and other metadata."""
    seq = create_seq("ATCGATCG", enum.SeqFormat.STR_DNA)
    original_contig_id = seq.contigs[0].id
    assert seq.id is not None
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id],
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA_GZB64,
    )

    seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    converted = repository.seqs[seq.id]
    assert converted.contigs[0].id == original_contig_id
    assert converted.id == seq.id


def test_convert_seq_format_case_normalization() -> None:
    """Conversion normalizes case to lowercase during compression."""
    # Create with uppercase sequence
    seq = create_seq("ATCGATCG", enum.SeqFormat.STR_DNA)
    assert seq.id is not None
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id],
        from_format=enum.SeqFormat.STR_DNA,
        to_format=enum.SeqFormat.STR_DNA_GZB64,
    )

    seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    converted = repository.seqs[seq.id]
    # Verify the nucleotide sequence is lowercase
    assert converted.contigs[0].get_nucleotide_seq() == "atcgatcg"


def test_convert_seq_format_with_gaps() -> None:
    """Conversion works with gap-inclusive formats."""
    sequence = "AT-CGATCG"
    seq = create_seq(sequence, enum.SeqFormat.STR_DNA_INCL_GAP)
    assert seq.id is not None
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id],
        from_format=enum.SeqFormat.STR_DNA_INCL_GAP,
        to_format=enum.SeqFormat.STR_DNA_INCL_GAP_GZB64,
    )

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == [seq.id]
    converted = repository.seqs[seq.id]
    assert converted.contigs[0].seq_format == enum.SeqFormat.STR_DNA_INCL_GAP_GZB64
    assert converted.contigs[0].get_nucleotide_seq() == sequence.lower().replace(
        "-", ""
    )


def test_convert_seq_format_bidirectional_gzb64_to_plain() -> None:
    """Convert from compressed back to plain format."""
    sequence = "ATCGATCG"
    seq = create_seq(sequence, enum.SeqFormat.STR_DNA_GZB64)
    assert seq.id is not None
    repository = SequenceRepository([seq])
    command_ = command.ConvertSeqFormatCommand(
        seq_ids=[seq.id],
        from_format=enum.SeqFormat.STR_DNA_GZB64,
        to_format=enum.SeqFormat.STR_DNA,
    )

    result = seq_service_convert_seq_format(
        SimpleNamespace(repository=repository),
        command_,  # type: ignore[arg-type]
    )

    assert result == [seq.id]
    converted = repository.seqs[seq.id]
    assert converted.contigs[0].seq_format == enum.SeqFormat.STR_DNA
    # Plain format stores lowercase directly
    assert converted.contigs[0].seq == sequence.lower()
    assert converted.contigs[0].get_nucleotide_seq() == sequence.lower()
