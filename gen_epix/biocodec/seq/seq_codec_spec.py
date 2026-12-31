"""Define SeqCodecSpec and supported ungapped nucleotide alphabets."""

from dataclasses import dataclass

from gen_epix.biocodec.seq.enum import Alphabet, RefSeqMode, SeqCodecId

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
class SeqCodecSpec:  # pylint: disable=too-many-instance-attributes
    """Represent the immutable spec of a sequence codec.

    Attributes:
        codec_id: Codec identifier.
        write_version: Frame version produced, if versioned.
        read_versions: Supported frame versions.
        ref_seq_mode: Whether a reference is forbidden, optional or required.
        supported_alphabets: Supported sequence alphabets.
        supports_filter_gaps: Whether encoding can remove target gaps.
        supports_batch: Whether multiple sequences can be encoded together.
        is_lossless: Whether encoding preserves the normalized sequence.
        supports_streaming: Whether sequences can be processed incrementally.
        supports_random_access: Whether indexed region access is available.
        supports_parallel: Whether parallel processing is supported.
        supports_progressive: Whether progressive decoding is supported.
        supports_transcoding: Whether conversion to another codec is supported.
    """

    codec_id: SeqCodecId
    write_version: int | None
    read_versions: frozenset[int]
    ref_seq_mode: RefSeqMode
    supported_alphabets: frozenset[Alphabet]
    supports_filter_gaps: bool = True
    supports_batch: bool = True
    is_lossless: bool = True
    supports_streaming: bool = False
    supports_random_access: bool = False
    supports_parallel: bool = False
    supports_progressive: bool = False
    supports_transcoding: bool = False

    @classmethod
    def for_framed_codec(
        cls,
        codec_id: SeqCodecId,
        write_version: int | None,
        supported_alphabets: frozenset[Alphabet],
        ref_seq_mode: RefSeqMode,
    ) -> SeqCodecSpec:
        """Build the shared lossless profile used by sequence-frame codecs.

        Args:
            codec_id: Identifier of the codec.
            write_version: Version produced, or None for an unversioned format.
            supported_alphabets: Sequence alphabets supported by the codec.
            ref_seq_mode: Reference sequence policy.

        Returns:
            A batch-capable, lossless profile supporting streaming and
            transcoding.
        """
        read_versions = (
            frozenset() if write_version is None else frozenset({write_version})
        )
        return cls(
            codec_id=codec_id,
            write_version=write_version,
            read_versions=read_versions,
            supported_alphabets=supported_alphabets,
            ref_seq_mode=ref_seq_mode,
            supports_streaming=True,
            supports_transcoding=True,
        )
