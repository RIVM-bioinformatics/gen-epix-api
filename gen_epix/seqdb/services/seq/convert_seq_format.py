"""Implement stored sequence representation conversion."""

import base64
from uuid import UUID

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.service import BaseSeqService


def seq_service_convert_seq_format(
    self: BaseSeqService, cmd: command.ConvertSeqFormatCommand
) -> list[UUID]:
    """Convert all contigs in the requested sequences to a new representation."""
    user_id = cmd.user.id if cmd.user else None

    # Special cases: nothing to do
    if (
        cmd.from_format == cmd.to_format
        and cmd.to_format not in enum.SeqFormatSet.REF_BASED.value
    ):
        return cmd.seq_ids
    if not cmd.seq_ids:
        return []

    with self.repository.uow() as uow:
        seqs: list[model.Seq] = self.repository.crud(
            uow,
            user_id,
            model.Seq,
            CrudOperation.READ_SOME,
            obj_ids=cmd.seq_ids,
        )
        seqs = [seq.model_copy(deep=True) for seq in seqs]
        references = _retrieve_references(self, uow, seqs, cmd)
        _convert_contigs(seqs, cmd, references)

        updated_ids: list[UUID] = self.repository.crud(
            uow,
            user_id,
            model.Seq,
            CrudOperation.UPDATE_SOME,
            objs=seqs,
            return_id=True,
        )
    return updated_ids


def _retrieve_references(
    service: BaseSeqService,
    uow: BaseUnitOfWork,
    seqs: list[model.Seq],
    cmd: command.ConvertSeqFormatCommand,
) -> dict[UUID, str]:
    """Retrieve all references needed to convert the requested sequences."""
    ref_seq_ids = {ref_id for seq in seqs for ref_id in seq.get_ref_seq_ids()}
    if cmd.to_ref_seq_id is not None:
        ref_seq_ids.add(cmd.to_ref_seq_id)
    return service.retrieve_ref_seqs(uow, sorted(ref_seq_ids)) if ref_seq_ids else {}


def _convert_contigs(
    seqs: list[model.Seq],
    cmd: command.ConvertSeqFormatCommand,
    references: dict[UUID, str],
) -> None:
    """Convert each contig after all of its references have been loaded."""
    for seq in seqs:
        for contig in seq.contigs:
            _convert_contig(contig, seq, cmd, references)


def _convert_contig(
    contig: model.Contig,
    seq: model.Seq,
    cmd: command.ConvertSeqFormatCommand,
    references: dict[UUID, str],
) -> None:
    """Convert one contig while preserving format and reference validation."""
    if contig.seq_format != cmd.from_format:
        raise ValueError(
            f"Sequence {seq.id} contains a contig in "
            f"{contig.seq_format.value} format, expected {cmd.from_format.value}"
        )

    ref_seq_id = contig.get_ref_seq_id()
    nucleotide_seq = contig.get_nucleotide_seq(
        references[ref_seq_id] if ref_seq_id is not None else None
    )
    codec = model.BaseSeq.SEQ_FORMAT_CODEC_MAP[cmd.to_format]
    if codec is None and cmd.to_format not in enum.SeqFormatSet.UNCOMPRESSED.value:
        raise ValueError(f"Unsupported target sequence format: {cmd.to_format}")
    if codec is None:
        encoded_seq = nucleotide_seq
    else:
        reference = (
            references[cmd.to_ref_seq_id] if cmd.to_ref_seq_id is not None else None
        )
        encoded_seq = base64.b64encode(
            codec.encode(nucleotide_seq, reference, filter_gaps=True)
        ).decode("ascii")

    contig.seq = encoded_seq
    contig.seq_format = cmd.to_format
