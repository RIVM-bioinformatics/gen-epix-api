"""Describe the encoding capabilities of a sequence codec."""

from dataclasses import dataclass

from gen_epix.biocodec.seq.enum import Alphabet, CodecId, RefSeqMode

NUCLEOTIDE_ALPHABETS = frozenset(
    {
        Alphabet.DNA_ACGT,
        Alphabet.DNA_ACGTN,
        Alphabet.DNA_IUPAC,
        Alphabet.RNA_ACGU,
        Alphabet.RNA_ACGUN,
        Alphabet.RNA_IUPAC,
    }
)


@dataclass(frozen=True)
class SeqCodecCapability:
    """Represent the immutable capabilities of a sequence codec."""

    codec_id: CodecId
    write_version: int | None
    read_versions: frozenset[int]
    alphabets: frozenset[Alphabet]
    ref_seq_mode: RefSeqMode
    alphabets: frozenset[Alphabet]
    supports_filter_gaps: bool = True
    supports_batch: bool = True
    is_lossless: bool = True
    supports_streaming: bool = False
    supports_random_access: bool = False
    supports_parallel: bool = False
    supports_progressive: bool = False
    supports_transcoding: bool = False
