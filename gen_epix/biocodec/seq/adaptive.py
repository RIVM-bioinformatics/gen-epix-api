"""Provide AdaptiveSeqCodec to select the smallest applicable sequence frame."""

from collections.abc import Iterable

from gen_epix.biocodec.seq.ascii import AsciiSeqCodec
from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.dna_compact import DnaCompactSeqCodec
from gen_epix.biocodec.seq.enum import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    RefSeqMode,
    SeqCodecId,
)
from gen_epix.biocodec.seq.gzip import GzipSeqCodec
from gen_epix.biocodec.seq.jdna import JdnaSeqCodec
from gen_epix.biocodec.seq.seq_codec_capability import SeqCodecCapability
from gen_epix.biocodec.seq.seq_info import SeqInfo


class AdaptiveSeqCodec(SeqCodec):
    """Choose the shortest frame among applicable codecs for each sequence.

    Outputs are native codec frames, not adaptive envelopes. A reference-free
    result ignores a supplied reference during decoding. DNA-COMPACT is
    readable but is excluded from selection.
    """

    CODEC_ID = SeqCodecId.ADAPTIVE
    CAPABILITY = SeqCodecCapability(
        codec_id=CODEC_ID,
        write_version=None,
        read_versions=frozenset(),
        alphabets=frozenset(ALPHABET_SYMBOLS_MAP),
        ref_seq_mode=RefSeqMode.OPTIONAL,
        supports_streaming=True,
        supports_transcoding=True,
    )

    @classmethod
    def _encode_many(
        cls, seqs: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        targets, reference = cls.validate_encode_args(
            cls.CAPABILITY, seqs, ref_seq, filter_gaps, Alphabet.AUTO_DETECT
        )
        result = []
        for target, alphabet in targets:
            seq = target.decode("ascii")
            frames = [
                AsciiSeqCodec.encode(seq, alphabet=alphabet),
                GzipSeqCodec.encode(seq),
            ]
            if reference is not None and cls._jdna_compatible(target, reference):
                frames.append(JdnaSeqCodec.encode(seq, ref_seq))
            result.append(min(frames, key=len))
        return result

    @staticmethod
    def _jdna_compatible(seq: bytes, ref_seq: bytes) -> bool:
        """Check whether canonical target and reference fit JDNA's codebook."""
        symbols = (
            ALPHABET_SYMBOLS_MAP[Alphabet.DNA_IUPAC]
            | ALPHABET_SYMBOLS_MAP[Alphabet.RNA_IUPAC]
        )
        return (
            set(seq.decode("ascii")) <= symbols
            and set(ref_seq.decode("ascii")) <= symbols
        )

    @staticmethod
    def _codec_for_frame(encoded_seq: bytes) -> type[SeqCodec]:
        """Select a decoder from the frame's codec signature.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If its codec signature is unknown.
        """
        if not isinstance(encoded_seq, bytes):
            raise TypeError("Sequence frame must be bytes")
        if encoded_seq.startswith(AsciiSeqCodec.CODEC_ID.value.to_bytes(4, "big")):
            return AsciiSeqCodec
        if encoded_seq.startswith(SeqCodecId.GZIP.value.to_bytes(2, "big")):
            return GzipSeqCodec
        if encoded_seq.startswith(JdnaSeqCodec.CODEC_ID.value.to_bytes(4, "big")):
            return JdnaSeqCodec
        if encoded_seq.startswith(DnaCompactSeqCodec.CODEC_ID.value.to_bytes(4, "big")):
            return DnaCompactSeqCodec
        raise ValueError("Unknown sequence codec signature")

    @classmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        if ref_seq is not None:
            cls.get_seq_hash(ref_seq)
        if max_decoded_length is not None and (
            not isinstance(max_decoded_length, int)
            or isinstance(max_decoded_length, bool)
            or max_decoded_length < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        result = []
        for frame in seqs:
            codec = cls._codec_for_frame(frame)
            info = codec.get_info(frame)
            reference = ref_seq if info.ref_based else None
            result.append(codec.decode(frame, reference, max_decoded_length))
        return result

    @classmethod
    def encode_with_best_reference(
        cls,
        seq: str,
        ref_seqs: Iterable[str],
        alphabet: Alphabet = Alphabet.AUTO_DETECT,
        codec_id: SeqCodecId | None = None,
    ) -> bytes:
        """Return the smallest reference-based frame for one sequence.

        Retrieve the chosen reference digest with ``get_info(frame).ref_seq_hash``
        and compare it to ``get_seq_hash(reference)``.

        Args:
            seq: Sequence to encode.
            ref_seqs: Candidate reference sequences.
            alphabet: Explicit alphabet or automatic detection.
            codec_id: Reference-capable codec to use, or None for automatic selection.

        Returns:
            The smallest frame among eligible reference encodings.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If no reference or applicable reference codec exists.
        """
        return cls.encode_many_with_best_reference([seq], ref_seqs, alphabet, codec_id)[
            0
        ]

    @classmethod
    def encode_many_with_best_reference(
        cls,
        seqs: Iterable[str],
        ref_seqs: Iterable[str],
        alphabet: Alphabet = Alphabet.AUTO_DETECT,
        codec_id: SeqCodecId | None = None,
    ) -> list[bytes]:
        """Return the smallest reference-based frame per input sequence.

        References are materialized once and must be nonempty. Each output
        declares the identity of the reference used to create it.

        Args:
            seqs: Sequences to encode in input order.
            ref_seqs: Candidate reference sequences.
            alphabet: Explicit alphabet or automatic detection.
            codec_id: Reference-capable codec to use, or None for automatic selection.

        Returns:
            The smallest eligible reference-based frame for each sequence.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If references or an eligible codec are unavailable.
        """
        cls._validate_batch_container(seqs, "seqs must be an iterable of strings")
        cls._validate_batch_container(
            ref_seqs, "ref_seqs must be an iterable of strings"
        )
        if codec_id is not None and not isinstance(codec_id, SeqCodecId):
            raise TypeError("codec_id must be a SeqCodecId or None")
        if codec_id not in (None, SeqCodecId.JDNA, SeqCodecId.DNA_COMPACT):
            raise ValueError(
                "Codec is unavailable or does not support reference encoding"
            )
        codec = (
            DnaCompactSeqCodec if codec_id == SeqCodecId.DNA_COMPACT else JdnaSeqCodec
        )
        # Validate and normalize the reference candidates once for the batch.
        references = list(ref_seqs)
        if not references:
            raise ValueError("At least one reference sequence is required")
        if any(not isinstance(reference, str) for reference in references):
            raise TypeError("References must be strings")
        targets, _ = cls.validate_encode_args(
            cls.CAPABILITY, list(seqs), None, False, alphabet
        )
        normalized_refs = [
            cls._prepare_reference(cls.CAPABILITY, reference)
            for reference in references
        ]
        # Compare complete frames, retaining the best result per target.
        result = []
        for target, resolved in targets:
            frames = [
                codec.encode(target.decode("ascii"), reference)
                for reference, normalized in zip(references, normalized_refs)
                if (
                    alphabet == Alphabet.AUTO_DETECT
                    or resolved in codec.CAPABILITY.alphabets
                )
                and normalized is not None
                and cls._jdna_compatible(target, normalized)
            ]
            if not frames:
                raise ValueError(
                    "No compatible reference codec for sequence and references"
                )
            result.append(min(frames, key=len))
        return result

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Return an exact size by trying the applicable encoders."""
        return len(cls.encode(seq, ref_seq, filter_gaps))

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Return metadata from the codec identified by the frame."""
        return AdaptiveSeqCodec._codec_for_frame(encoded_seq).get_info(
            encoded_seq, decode
        )

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Return sequence metadata using the frame's codec."""
        return cls._codec_for_frame(encoded_seq).get_seq_info(encoded_seq)
