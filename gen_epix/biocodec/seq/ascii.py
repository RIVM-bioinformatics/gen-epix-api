"""Provide AsciiSeqCodec for uncompressed canonical sequence frames."""

from collections.abc import Iterable
from typing import Final

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import (
    ALPHABET_SYMBOLS_MAP,
    Alphabet,
    RefSeqMode,
    SeqCodecId,
)
from gen_epix.biocodec.seq.seq_codec_capability import SeqCodecCapability
from gen_epix.biocodec.seq.seq_info import SeqInfo


class AsciiSeqCodec(SeqCodec):
    """Encode sequences without compression, with a version and alphabet header.

    The frame contains no checksum; content that changes to another permitted
    symbol cannot be detected as corruption.
    """

    CODEC_ID = SeqCodecId.ASCII
    CAPABILITY = SeqCodecCapability(
        codec_id=CODEC_ID,
        write_version=1,
        read_versions=frozenset({1}),
        alphabets=frozenset(ALPHABET_SYMBOLS_MAP),
        ref_seq_mode=RefSeqMode.FORBIDDEN,
        supports_streaming=True,
        supports_transcoding=True,
    )

    _MAGIC: Final = SeqCodecId.ASCII.value.to_bytes(4, "big")
    _VERSION: Final = 1
    _HEADER_SIZE: Final = 6

    @classmethod
    def encode(
        cls,
        seq: str,
        ref_seq: str | None = None,
        filter_gaps: bool = False,
        *,
        alphabet: Alphabet = Alphabet.AUTO_DETECT,
    ) -> bytes:
        """Encode one sequence using the specified or detected alphabet.

        Args:
            seq: Sequence to encode.
            ref_seq: Must be None; ASCII encoding does not use a reference.
            filter_gaps: Whether to discard target gap symbols.
            alphabet: Declared alphabet, or automatic detection.

        Returns:
            An uncompressed, versioned ASCII frame.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If the sequence or codec options are invalid.
        """
        return cls._encode_inputs([seq], ref_seq, filter_gaps, alphabet)[0]

    @classmethod
    def encode_many(
        cls,
        seqs: Iterable[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
        *,
        alphabet: Alphabet = Alphabet.AUTO_DETECT,
    ) -> list[bytes]:
        """Encode independent frames from an iterable of sequences.

        Args:
            seqs: Sequences to encode in input order.
            ref_seq: Must be None; ASCII encoding does not use a reference.
            filter_gaps: Whether to discard target gap symbols.
            alphabet: Declared alphabet, or automatic detection per sequence.

        Returns:
            One frame per input sequence, in order.

        Raises:
            TypeError: If an argument has an invalid type.
            ValueError: If a sequence or codec option is invalid.
        """
        cls._validate_batch_container(seqs, "seqs must be an iterable of strings")
        return cls._encode_inputs(list(seqs), ref_seq, filter_gaps, alphabet)

    @classmethod
    def _encode_inputs(
        cls, seqs: list[str], ref_seq: str | None, filter_gaps: bool, alphabet: Alphabet
    ) -> list[bytes]:
        targets, _ = cls.validate_encode_args(
            cls.CAPABILITY, seqs, ref_seq, filter_gaps, alphabet
        )
        return [
            cls._MAGIC + bytes((cls._VERSION, resolved.value)) + seq
            for seq, resolved in targets
        ]

    @classmethod
    def _encode_many(
        cls, seqs: list[str], ref_seq: str | None = None, filter_gaps: bool = False
    ) -> list[bytes]:
        return cls._encode_inputs(seqs, ref_seq, filter_gaps, Alphabet.AUTO_DETECT)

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
            raise ValueError("ASCII does not use a reference sequence")
        if max_decoded_length is not None and (
            not isinstance(max_decoded_length, int)
            or isinstance(max_decoded_length, bool)
            or max_decoded_length < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        result = []
        for frame in seqs:
            seq, _ = cls._read_frame(frame)
            if max_decoded_length is not None and len(seq) > max_decoded_length:
                raise ValueError("Decoded sequence exceeds maximum length")
            result.append(seq)
        return result

    @classmethod
    def _read_frame(cls, frame: bytes) -> tuple[str, Alphabet]:
        """Validate a frame and return its canonical sequence and alphabet.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the header or sequence content is invalid.
        """
        if not isinstance(frame, bytes):
            raise TypeError("Sequence frame must be bytes")
        if len(frame) < cls._HEADER_SIZE or frame[:4] != cls._MAGIC:
            raise ValueError("Invalid ASCII sequence header")
        if frame[4] != cls._VERSION:
            raise ValueError("Unsupported ASCII sequence version")
        try:
            alphabet = Alphabet(frame[5])
            symbols = ALPHABET_SYMBOLS_MAP[alphabet]
            seq = frame[cls._HEADER_SIZE :].decode("ascii")
        except (ValueError, KeyError, UnicodeDecodeError) as error:
            raise ValueError("Invalid ASCII sequence alphabet or content") from error
        if seq != seq.lower() or not set(seq) <= symbols:
            raise ValueError("Invalid ASCII sequence content")
        return seq, alphabet

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Return the exact encoded size after validating the input."""
        targets, _ = cls.validate_encode_args(
            cls.CAPABILITY, [seq], ref_seq, filter_gaps, Alphabet.AUTO_DETECT
        )
        return cls._HEADER_SIZE + len(targets[0][0])

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect the frame and calculate its canonical sequence identity.

        Raises:
            TypeError: If the frame or decode flag has an invalid type.
            ValueError: If the frame is malformed.
        """
        if not isinstance(decode, bool):
            raise TypeError("decode must be a boolean")
        seq, alphabet = AsciiSeqCodec._read_frame(encoded_seq)
        return SeqInfo(
            codec_id=SeqCodecId.ASCII,
            codec_version=AsciiSeqCodec._VERSION,
            encoded_size=len(encoded_seq),
            decoded_size=len(seq),
            shape=(len(seq),),
            is_lossless=True,
            alphabet=alphabet,
            seq_hash=SeqCodec.get_seq_hash(seq),
            dependencies=(),
            block_count=1,
            has_index=False,
            ref_based=False,
        )

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Return validated ASCII frame metadata."""
        return cls.get_info(encoded_seq)
