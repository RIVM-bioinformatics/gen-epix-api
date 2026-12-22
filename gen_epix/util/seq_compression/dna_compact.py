"""Provide the DNA-COMPACT-based sequence compressor."""

from __future__ import annotations

import hashlib
import struct
from typing import NamedTuple


class DnaCompactSeqCompressor:
    """Encapsulate the independent DNA-COMPACT-based compressor.

    Only framing is implemented so far; compression and decompression are not
    yet available. The implementation is based on Li P, Wang S, Kim J, Xiong H,
    Ohno-Machado L, et al. (2013), DNA-COMPACT: DNA COMpression Based on a
    Pattern-Aware Contextual Modeling Technique, PLoS ONE 8(11), e80377,
    doi:10.1371/journal.pone.0080377. Its format is not compatible with the
    original tool.
    """

    _MAGIC = b"DNAC"
    _VERSION = 1
    _REFERENCE_FREE = 0
    _REFERENCE_BASED = 1
    _ZERO_DIGEST = bytes(32)
    _HEADER = struct.Struct(">4sBBQQ32s32s")
    _CHECKSUM_SIZE = hashlib.sha256().digest_size

    class _Frame(NamedTuple):
        """Represent a validated frame and its expected decoded content."""

        decoded_length: int
        decoded_digest: bytes
        payload: bytes

    @classmethod
    def _pack_frame(
        cls, sequence: bytes, payload: bytes, reference: bytes | None
    ) -> bytes:
        """Frame a payload with sequence and optional reference identities.

        Args:
            sequence: The normalized sequence represented by the payload.
            payload: Codec-specific compressed data.
            reference: The normalized reference, or None for reference-free data.

        Returns:
            A versioned frame with an integrity checksum.
        """
        mode = cls._REFERENCE_FREE if reference is None else cls._REFERENCE_BASED
        reference_digest = (
            cls._ZERO_DIGEST
            if reference is None
            else hashlib.sha256(reference).digest()
        )
        # TODO: The paper does not define framing; this independent format is a
        # best-guess design and is not compatible with the original tool.
        header = cls._HEADER.pack(
            cls._MAGIC,
            cls._VERSION,
            mode,
            len(sequence),
            len(payload),
            hashlib.sha256(sequence).digest(),
            reference_digest,
        )
        content = header + payload
        return content + hashlib.sha256(content).digest()

    @classmethod
    def _unpack_frame(
        cls, frame: bytes, max_decoded_length: int, reference: bytes | None
    ) -> DnaCompactSeqCompressor._Frame:
        """Validate a frame and return its payload and decoded-sequence metadata.

        The caller must validate the reconstructed sequence against the returned
        length and digest. The maximum applies before decoded data is allocated.

        Args:
            frame: The complete framed payload.
            max_decoded_length: Caller-supplied maximum decoded length in bytes.
            reference: The normalized reference, or None for reference-free data.

        Returns:
            The validated payload and the expected decoded sequence metadata.

        Raises:
            ValueError: If the limit, frame or supplied reference is invalid.
        """
        if isinstance(max_decoded_length, bool) or not isinstance(
            max_decoded_length, int
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        if max_decoded_length < 0:
            raise ValueError("Maximum decoded length must be a non-negative integer")
        if len(frame) < cls._HEADER.size + cls._CHECKSUM_SIZE:
            raise ValueError("Truncated sequence frame")

        magic, version, mode, decoded_length, payload_length, digest, ref_digest = (
            cls._HEADER.unpack_from(frame)
        )
        if (
            magic != cls._MAGIC
            or version != cls._VERSION
            or mode not in (cls._REFERENCE_FREE, cls._REFERENCE_BASED)
        ):
            raise ValueError("Unsupported sequence frame")
        if decoded_length > max_decoded_length:
            raise ValueError("Decoded sequence exceeds the supplied maximum")
        if len(frame) != cls._HEADER.size + payload_length + cls._CHECKSUM_SIZE:
            raise ValueError("Invalid sequence frame length")
        if (
            hashlib.sha256(frame[: -cls._CHECKSUM_SIZE]).digest()
            != frame[-cls._CHECKSUM_SIZE :]
        ):
            raise ValueError("Sequence frame checksum mismatch")

        if mode == cls._REFERENCE_FREE:
            if reference is not None or ref_digest != cls._ZERO_DIGEST:
                raise ValueError("Reference supplied for reference-free sequence frame")
        elif reference is None or hashlib.sha256(reference).digest() != ref_digest:
            raise ValueError("Missing or incorrect reference sequence")
        return cls._Frame(
            decoded_length, digest, frame[cls._HEADER.size : -cls._CHECKSUM_SIZE]
        )
