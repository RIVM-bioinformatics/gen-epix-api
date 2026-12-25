"""Construct encoded sequence frames for SeqDB tests."""

import base64

from gen_epix.biocodec import DnaCompactSeqCodec, JdnaSeqCodec


def encode_dna_compact(seqs: list[str], ref_seq: str | None = None) -> list[str]:
    return [
        base64.b64encode(frame).decode("ascii")
        for frame in DnaCompactSeqCodec.encode_many(seqs, ref_seq)
    ]


def encode_jdna(seqs: list[str], ref_seq: str | None = None) -> list[str]:
    return [
        base64.b64encode(frame).decode("ascii")
        for frame in JdnaSeqCodec.encode_many(seqs, ref_seq)
    ]
