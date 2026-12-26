"""Expose biological sequence codecs, metadata, and codec exceptions.

The codec API includes SeqCodec, AsciiSeqCodec, AdaptiveSeqCodec,
DnaCompactSeqCodec, GzipSeqCodec and JdnaSeqCodec. Alphabet,
ALPHABET_SYMBOLS_MAP, SeqCodecId, RefSeqMode and CodecParameter describe
the supported vocabulary. SeqInfo and SeqCodecCapability describe frames
and codec capability; UnsupportedOperationError signals unsupported operations.
"""

from gen_epix.biocodec.exception import (
    UnsupportedOperationError as UnsupportedOperationError,
)
from gen_epix.biocodec.seq import ALPHABET_SYMBOLS_MAP as ALPHABET_SYMBOLS_MAP
from gen_epix.biocodec.seq import AdaptiveSeqCodec as AdaptiveSeqCodec
from gen_epix.biocodec.seq import Alphabet as Alphabet
from gen_epix.biocodec.seq import AsciiSeqCodec as AsciiSeqCodec
from gen_epix.biocodec.seq import CodecParameter as CodecParameter
from gen_epix.biocodec.seq import DnaCompactSeqCodec as DnaCompactSeqCodec
from gen_epix.biocodec.seq import GzipSeqCodec as GzipSeqCodec
from gen_epix.biocodec.seq import JdnaSeqCodec as JdnaSeqCodec
from gen_epix.biocodec.seq import RefSeqMode as RefSeqMode
from gen_epix.biocodec.seq import SeqCodec as SeqCodec
from gen_epix.biocodec.seq import SeqCodecCapability as SeqCodecCapability
from gen_epix.biocodec.seq import SeqCodecId as SeqCodecId
from gen_epix.biocodec.seq import SeqInfo as SeqInfo
