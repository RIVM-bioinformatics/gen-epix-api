"""Describe the encoding capabilities of a sequence codec."""

from dataclasses import dataclass

from gen_epix.biocodec.seq.enum import CodecId, ReferenceMode, SeqType


@dataclass(frozen=True)
class SeqCodecCapability:
    """Represent the immutable capabilities of a sequence codec."""

    codec_id: CodecId
    write_version: int
    read_versions: frozenset[int]
    seq_types: frozenset[SeqType]
    reference_mode: ReferenceMode
    reference_types: frozenset[SeqType]
    supports_filter_gaps: bool = True
    supports_batch: bool = True
    is_lossless: bool = True
    supports_streaming: bool = False
    supports_random_access: bool = False
    supports_parallel: bool = False
    supports_progressive: bool = False
    supports_transcoding: bool = False
