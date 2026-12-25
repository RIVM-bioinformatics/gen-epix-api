"""Codecs to compress and decompress different types of biological data."""

from gen_epix.biocodec.seq import SEQ_TYPE_SYMBOLS_MAP as SEQ_TYPE_SYMBOLS_MAP
from gen_epix.biocodec.seq import CodecId as CodecId
from gen_epix.biocodec.seq import CodecParameter as CodecParameter
from gen_epix.biocodec.seq import DnaCompactSeqCodec as DnaCompactSeqCodec
from gen_epix.biocodec.seq import GzipSeqCodec as GzipSeqCodec
from gen_epix.biocodec.seq import JdnaSeqCodec as JdnaSeqCodec
from gen_epix.biocodec.seq import ReferenceMode as ReferenceMode
from gen_epix.biocodec.seq import SeqCodec as SeqCodec
from gen_epix.biocodec.seq import SeqCodecCapability as SeqCodecCapability
from gen_epix.biocodec.seq import SeqInfo as SeqInfo
from gen_epix.biocodec.seq import SeqType as SeqType
