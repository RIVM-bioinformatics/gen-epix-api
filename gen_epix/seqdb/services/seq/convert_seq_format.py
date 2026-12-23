"""Implement stored sequence representation conversion."""

from uuid import UUID

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.model.seq.base import encode_ascii_as_gzip_base64
from gen_epix.seqdb.domain.service import BaseSeqService
from gen_epix.util import compress_seqs_with_dna_compact_base64


def seq_service_convert_seq_format(
    self: BaseSeqService, cmd: command.ConvertSeqFormatCommand
) -> list[UUID]:
    """Convert all contigs in the requested sequences to a new representation."""
    user_id = cmd.user.id if cmd.user else None

    # Special cases: nothing to do
    if cmd.from_format == cmd.to_format:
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

        for seq in seqs:
            for contig in seq.contigs:
                if contig.seq_format != cmd.from_format:
                    raise ValueError(
                        f"Sequence {seq.id} contains a contig in "
                        f"{contig.seq_format.value} format, expected "
                        f"{cmd.from_format.value}"
                    )

                nucleotide_seq = contig.get_nucleotide_seq()
                if cmd.to_format in enum.SeqFormatSet.UNCOMPRESSED.value:
                    encoded_seq = nucleotide_seq
                elif cmd.to_format in enum.SeqFormatSet.GZIP_BASE64.value:
                    encoded_seq = encode_ascii_as_gzip_base64(nucleotide_seq)
                elif cmd.to_format == enum.SeqFormat.DNA_COMPACT_B64:
                    # TODO: add ref seq from cmd, once it is supported
                    encoded_seq = compress_seqs_with_dna_compact_base64(
                        [nucleotide_seq]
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
