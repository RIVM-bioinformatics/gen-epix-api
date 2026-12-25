"""Implement stored sequence representation conversion."""

from uuid import UUID

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.model.seq.base import encode_ascii_as_gzip_base64
from gen_epix.seqdb.domain.service import BaseSeqService
from gen_epix.util import encode_seqs_as_dna_compact_base64, encode_seqs_as_jdna_base64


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

        ref_seq_ids = {ref_id for seq in seqs for ref_id in seq.get_ref_seq_ids()}
        if cmd.to_ref_seq_id is not None:
            ref_seq_ids.add(cmd.to_ref_seq_id)
        references = (
            self.retrieve_ref_seqs(uow, sorted(ref_seq_ids)) if ref_seq_ids else {}
        )

        for seq in seqs:
            for contig in seq.contigs:
                if contig.seq_format != cmd.from_format:
                    raise ValueError(
                        f"Sequence {seq.id} contains a contig in "
                        f"{contig.seq_format.value} format, expected "
                        f"{cmd.from_format.value}"
                    )

                ref_seq_id = contig.get_ref_seq_id()
                nucleotide_seq = contig.get_nucleotide_seq(
                    references[ref_seq_id] if ref_seq_id is not None else None
                )
                if cmd.to_format in enum.SeqFormatSet.UNCOMPRESSED.value:
                    encoded_seq = nucleotide_seq
                elif cmd.to_format in enum.SeqFormatSet.GZIP_BASE64.value:
                    encoded_seq = encode_ascii_as_gzip_base64(nucleotide_seq)
                elif cmd.to_format in {
                    enum.SeqFormat.DNA_COMPACT_B64,
                    enum.SeqFormat.DNA_COMPACT_REF_BASED_B64,
                }:
                    encoded_seq = encode_seqs_as_dna_compact_base64(
                        [nucleotide_seq],
                        ref_seq=(
                            references[cmd.to_ref_seq_id]
                            if cmd.to_ref_seq_id is not None
                            else None
                        ),
                    )[0]
                elif cmd.to_format == enum.SeqFormat.JDNA_REF_BASED_B64:
                    assert cmd.to_ref_seq_id is not None
                    encoded_seq = encode_seqs_as_jdna_base64(
                        [nucleotide_seq], references[cmd.to_ref_seq_id]
                    )[0]
                else:
                    raise ValueError(
                        f"Unsupported target sequence format: {cmd.to_format}"
                    )

                contig.seq = encoded_seq
                contig.seq_format = cmd.to_format

        updated_ids: list[UUID] = self.repository.crud(
            uow,
            user_id,
            model.Seq,
            CrudOperation.UPDATE_SOME,
            objs=seqs,
            return_id=True,
        )
    return updated_ids
