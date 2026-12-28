"""Provide JdnaSeqCodec, an independently framed reference-based sequence codec."""

# pylint: disable=too-many-lines

from __future__ import annotations

import binascii
import gzip
import hashlib
import struct
from uuid import UUID

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import RefSeqMode, SeqCodecId
from gen_epix.biocodec.seq.jdna.record_encoder import RecordEncoder
from gen_epix.biocodec.seq.jdna.record_reader import RecordReader
from gen_epix.biocodec.seq.jdna.sparse_index import SparseIndex
from gen_epix.biocodec.seq.seq_codec_spec import NUCLEOTIDE_ALPHABETS, SeqCodecSpec
from gen_epix.biocodec.seq.seq_info import SeqInfo


class JdnaSeqCodec(SeqCodec):
    """Encapsulates independently framed, reference-based nucleotide compression.

    The encoder uses the on-demand indexing method described by Alves et al.
    (2015), doi:10.1371/journal.pone.0132460. The compressed bytes use a
    custom format, not the published JDNA tool's file format: each sequence
    has a versioned frame containing GZIP-compressed, packed records, sequence
    and reference digests, and a frame checksum. The published tool cannot
    decode these frames. Decoding requires the same reference used to encode.

    The codec accepts the full IUPAC nucleotide alphabet, normalizes case, and
    can optionally remove target gaps. It can match distant reference regions,
    exact circular rotations, and reverse-complement spans, and resynchronize
    after large insertions or deletions. It builds sparse reference indexes
    lazily, reuses them across sequences, and compares local record costs when
    choosing copies, substitutions, runs, and literals.

    Decoding checks frame integrity, the reference and decoded sequence
    digests, and any requested decoded-length limit without rebuilding the
    index. Metadata is untrusted until the frame is fully decoded; checksums
    and digests do not authenticate its origin.
    """

    CODEC_ID = SeqCodecId.JDNA
    SPEC = SeqCodecSpec.for_framed_codec(
        codec_id=CODEC_ID,
        write_version=1,
        supported_alphabets=NUCLEOTIDE_ALPHABETS,
        ref_seq_mode=RefSeqMode.REQUIRED,
    )
    # Codebook order is part of the packed-record wire format.
    _CODES = {symbol: index for index, symbol in enumerate(b"acgturyswkmbdhvn")}
    _DECODE_CODES = bytes(_CODES)
    _LITERAL_HEX = bytes.maketrans(_DECODE_CODES, b"0123456789abcdef")
    _HEX_LITERAL = bytes.maketrans(b"0123456789abcdef", _DECODE_CODES)
    _COMPLEMENT = bytes.maketrans(_DECODE_CODES, b"tgcaayrswmkvhdbn")
    _HEADER = struct.Struct(">4sBBQQ32s32s")
    _CHECKSUM_SIZE = 32
    _BLOCK_SIZE = 250_000_000
    _SEED = 22
    _LOCAL_WINDOW = 120
    _INDEX_WINDOW = 200
    _GLOBAL_SEED = 19
    _GLOBAL_STRIDE = 64
    _GLOBAL_CANDIDATES = 8
    _GLOBAL_LOOKAHEAD = 128
    _GLOBAL_NEIGHBORHOODS = (1024, 8192, 65536)
    _MATCH_CHUNK_SIZE = 1024
    _CHUNK_SIZE = 8192
    _MAX_UINT = (1 << 64) - 1
    _RECORD_INTEGER_TOO_LARGE_MESSAGE = "Record integer exceeds 64 bits"

    @staticmethod
    def _normalize(seq: str, filter_gaps: bool = False) -> bytes:
        """Normalize a nucleotide sequence to lowercase ASCII bytes.

        Args:
            seq: The nucleotide sequence to normalize.
            filter_gaps: Whether to remove gap characters ('-').

        Raises:
            TypeError: If the sequence is not a string.
            ValueError: If the sequence contains invalid IUPAC symbols.

        Returns:
            The normalized sequence as lowercase ASCII bytes.
        """
        if not isinstance(seq, str):
            raise TypeError("Sequences must be strings")
        try:
            normalized_seq = seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Sequence contains invalid IUPAC symbols") from error
        if filter_gaps:
            normalized_seq = normalized_seq.replace(b"-", b"")
        if normalized_seq.translate(None, JdnaSeqCodec._DECODE_CODES):
            raise ValueError("Sequence contains invalid IUPAC symbols")
        return normalized_seq

    @staticmethod
    def _check_limit(limit: int | None) -> None:
        """Reject invalid decoded-length limits.

        Raises:
            ValueError: If the limit is not a non-negative integer or None.
        """
        if limit is not None and (
            not isinstance(limit, int) or isinstance(limit, bool) or limit < 0
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")

    @staticmethod
    def _varint(value: int) -> bytes:
        """Encode a non-negative integer as an unsigned 64-bit LEB128 value.

        Raises:
            ValueError: If the value is outside the 64-bit range.
        """
        if not 0 <= value <= JdnaSeqCodec._MAX_UINT:
            raise ValueError(JdnaSeqCodec._RECORD_INTEGER_TOO_LARGE_MESSAGE)
        output = bytearray()
        while value >= 128:
            output.append((value & 127) | 128)
            value >>= 7
        output.append(value)
        return bytes(output)

    @staticmethod
    def _integer_cost(value: int) -> int:
        return max(1, (value.bit_length() + 6) // 7)

    @staticmethod
    def _literal_cost(length: int) -> int:
        return (
            0
            if not length
            else 1 + JdnaSeqCodec._integer_cost(length) + (length + 1) // 2
        )

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Estimate frame bytes using packed literals and framing overhead.

        Args:
            seq: The nucleotide sequence to encode.
            ref_seq: The reference sequence for delta encoding.
            filter_gaps: Whether to remove gap characters ('-') from the sequence.

        Returns:
            The estimated size of the encoded frame in bytes.
        """
        cls._encode_many([], ref_seq, filter_gaps)
        ascii_seq = cls._normalize(seq, filter_gaps)
        return (
            cls._HEADER.size
            + cls._CHECKSUM_SIZE
            + 20
            + cls._literal_cost(len(ascii_seq))
        )

    @staticmethod
    def _copy_cost(ref_cursor: int, ref_pos: int, length: int) -> int:
        """Calculate the cost of copying a sequence segment from the reference.

        Args:
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to copy from.
            length: Length of the segment to copy.

        Returns:
            The estimated cost in bytes of the copy operation.
        """
        delta = ref_pos - ref_cursor
        encoded_delta = 2 * delta if delta >= 0 else -2 * delta - 1
        return (
            1
            + JdnaSeqCodec._integer_cost(encoded_delta)
            + JdnaSeqCodec._integer_cost(length)
        )

    @staticmethod
    def _literal(output: bytearray, ascii_seq: bytes) -> None:
        """Encode a literal sequence segment into the output bytearray.

        Args:
            output: The bytearray to append the encoded literal to.
            ascii_seq: The normalized ASCII sequence segment to encode.

        """
        if not ascii_seq:
            return
        output.append(2)
        output.extend(JdnaSeqCodec._varint(len(ascii_seq)))
        # Map each nucleotide to a nibble, padding the last byte when needed.
        for index in range(0, len(ascii_seq), JdnaSeqCodec._CHUNK_SIZE):
            hexadecimal = ascii_seq[index : index + JdnaSeqCodec._CHUNK_SIZE].translate(
                JdnaSeqCodec._LITERAL_HEX
            )
            if len(hexadecimal) % 2:
                hexadecimal += b"0"
            output.extend(binascii.unhexlify(hexadecimal))

    @staticmethod
    def _extend_match(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        target_pos: int,
        ref_pos: int,
        end: int,
        seed: int,
    ) -> int:
        """Extend a match between target and reference sequences.

        Args:
            ascii_seq: The target sequence.
            ascii_ref_seq: The reference sequence.
            target_pos: Starting position in the target sequence.
            ref_pos: Starting position in the reference sequence.
            end: End position in the target sequence.
            seed: Initial match length.

        Returns:
            The length of the extended match.
        """
        length = seed
        max_length = min(end - target_pos, len(ascii_ref_seq) - ref_pos)
        # Compare whole chunks first, then locate the exact mismatch byte.
        while (
            length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length
            and ascii_seq[
                target_pos + length : target_pos
                + length
                + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
            == ascii_ref_seq[
                ref_pos + length : ref_pos + length + JdnaSeqCodec._MATCH_CHUNK_SIZE
            ]
        ):
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        # Compare remaining nucleotides one by one to extend the match as far as possible.
        while (
            length < max_length
            and ascii_seq[target_pos + length] == ascii_ref_seq[ref_pos + length]
        ):
            length += 1
        return length

    @staticmethod
    def _extend_reverse_match(
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        target_pos: int,
        ref_pos: int,
        end: int,
    ) -> int:
        """Extend a match in the reverse direction between target and reference sequences.

        Args:
            ascii_seq: The target sequence.
            ascii_ref_seq: The reference sequence.
            target_pos: Starting position in the target sequence.
            ref_pos: Starting position in the reference sequence.
            end: End position in the target sequence.

        Returns:
            The length of the extended reverse match.
        """
        length = JdnaSeqCodec._GLOBAL_SEED
        max_length = min(end - target_pos, ref_pos + JdnaSeqCodec._GLOBAL_SEED)
        # Move backward through the reference while the target moves forward.
        while length + JdnaSeqCodec._MATCH_CHUNK_SIZE <= max_length:
            ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length
            if (
                ascii_seq[
                    target_pos + length : target_pos
                    + length
                    + JdnaSeqCodec._MATCH_CHUNK_SIZE
                ]
                != ascii_ref_seq[
                    ref_end - JdnaSeqCodec._MATCH_CHUNK_SIZE : ref_end
                ].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            ):
                break
            length += JdnaSeqCodec._MATCH_CHUNK_SIZE
        # Compare remaining nucleotides one by one to extend the reverse match as far as possible.
        while length < max_length:
            ref_pos_next = ref_pos + JdnaSeqCodec._GLOBAL_SEED - length - 1
            if (
                ascii_seq[target_pos + length]
                != JdnaSeqCodec._COMPLEMENT[ascii_ref_seq[ref_pos_next]]
            ):
                break
            length += 1
        return length

    @staticmethod
    def _write_copy(
        records: bytearray, ref_cursor: int, ref_pos: int, length: int, *, reverse: bool
    ) -> int:
        """Write a copy operation to the records.

        Args:
            records: The bytearray to append the copy operation to.
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to copy from.
            length: Length of the sequence to copy.
            reverse: Whether the copy is in the reverse direction.

        Returns:
            The new reference cursor position after the copy.
        """
        delta = ref_pos - ref_cursor
        records.append(4 if reverse else 0)
        # Zigzag encoding keeps small positive and negative cursor deltas compact.
        records.extend(
            JdnaSeqCodec._varint(2 * delta if delta >= 0 else -2 * delta - 1)
        )
        records.extend(JdnaSeqCodec._varint(length))
        return ref_pos + length

    @staticmethod
    def _emit_match(  # pylint: disable=too-many-arguments,too-many-positional-arguments
        records: bytearray,
        ascii_seq: bytes,
        pending: int,
        target_pos: int,
        ref_cursor: int,
        ref_pos: int,
        length: int,
        *,
        reverse: bool,
        snp: bool = False,
    ) -> tuple[int, int]:
        """Emit a match operation, optionally using a SNP optimization.

        Args:
            records: The bytearray to append operations to.
            ascii_seq: The target sequence.
            pending: Position of the first pending base in the target sequence.
            target_pos: Current position in the target sequence.
            ref_cursor: Current position in the reference sequence.
            ref_pos: Position in the reference sequence to match against.
            length: Length of the match.
            reverse: Whether the match is in the reverse direction.
            snp: Whether SNP optimization is allowed.

        Returns:
            A tuple of the new reference cursor and the new target position.
        """
        prefix_length = target_pos - pending
        # Contiguous matches need no pending literal or reference displacement.
        if prefix_length == 0 and ref_pos == ref_cursor:
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor, ref_pos, length, reverse=reverse
                ),
                target_pos + length,
            )
        # Encode a single aligned difference as a substitution before the copy.
        if snp and prefix_length == 1 and ref_pos == ref_cursor + 1 and length >= 5:
            records.extend((1, JdnaSeqCodec._CODES[ascii_seq[pending]]))
            return (
                JdnaSeqCodec._write_copy(
                    records, ref_cursor + 1, ref_pos, length, reverse=False
                ),
                target_pos + length,
            )
        # Compare keeping the whole span literal with literal, substitution and copy.
        literal_cost = JdnaSeqCodec._literal_cost(prefix_length + length)
        copy_cost = JdnaSeqCodec._literal_cost(prefix_length) + JdnaSeqCodec._copy_cost(
            ref_cursor, ref_pos, length
        )
        use_snp = False
        if snp:
            snp_cost = (
                JdnaSeqCodec._literal_cost(prefix_length - 1)
                + 2
                + JdnaSeqCodec._copy_cost(ref_cursor + 1, ref_pos, length)
            )
            if snp_cost <= copy_cost:
                copy_cost = snp_cost
                use_snp = True
        # Leave the span pending when a copy would cost more than a literal.
        if literal_cost < copy_cost:
            return ref_cursor, pending
        if use_snp:
            JdnaSeqCodec._literal(records, ascii_seq[pending : target_pos - 1])
            records.extend((1, JdnaSeqCodec._CODES[ascii_seq[target_pos - 1]]))
            ref_cursor += 1
        else:
            JdnaSeqCodec._literal(records, ascii_seq[pending:target_pos])
        # Encode the copy operation after handling the literal and substitution cases.
        ref_cursor = JdnaSeqCodec._write_copy(
            records, ref_cursor, ref_pos, length, reverse=reverse
        )
        return ref_cursor, target_pos + length

    @staticmethod
    def _initial_anchor_votes(  # pylint: disable=too-many-locals
        ascii_seq: bytes, sparse_index: SparseIndex
    ) -> dict[tuple[bool, int], int]:
        """Compute initial anchor votes for the target sequence against the sparse index.

        Args:
            ascii_seq: The normalized ASCII target sequence.
            sparse_index: The sparse index of the reference sequence.

        Returns:
            A dictionary mapping (is_reverse, position) to vote counts.
        """
        ascii_ref_seq = sparse_index.ascii_ref_seq
        ref_seq_length = len(ascii_ref_seq)
        forward_index = sparse_index.get_positions()
        canonical_index = sparse_index.get_canonical_positions()
        last_seed = len(ascii_seq) - JdnaSeqCodec._GLOBAL_SEED
        target_positions: set[int] = set()
        # Vote from windows near the beginning, middle and end of the target.
        for window_start in (
            0,
            last_seed // 2,
            max(0, last_seed - JdnaSeqCodec._GLOBAL_STRIDE + 1),
        ):
            target_positions.update(
                range(
                    window_start,
                    min(window_start + JdnaSeqCodec._GLOBAL_STRIDE, last_seed + 1),
                )
            )
        # Evaluate the candidate anchor positions to ensure they are within valid bounds of the reference sequence.
        votes: dict[tuple[bool, int], int] = {}
        for target_pos in sorted(target_positions):
            seed = ascii_seq[target_pos : target_pos + JdnaSeqCodec._GLOBAL_SEED]
            for ref_pos in forward_index.get(seed) or ():
                # Modulo arithmetic groups seeds supporting the same rotation.
                start = (ref_pos - target_pos) % ref_seq_length
                key = False, start
                votes[key] = votes.get(key, 0) + 1
            if b"u" in seed:
                continue
            reverse = seed.translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            for ref_pos, _ in canonical_index.get(min(seed, reverse)) or ():
                if (
                    ascii_ref_seq[ref_pos : ref_pos + JdnaSeqCodec._GLOBAL_SEED]
                    != reverse
                ):
                    continue
                ref_end = ref_pos + JdnaSeqCodec._GLOBAL_SEED + target_pos
                key = True, ref_end
                votes[key] = votes.get(key, 0) + 1
        return votes

    @staticmethod
    def _encode_initial_anchor(
        ascii_seq: bytes, sparse_index: SparseIndex
    ) -> bytes | None:
        """Encode the initial anchor for the given target sequence using the sparse index.

        Args:
            ascii_seq: The normalized ASCII target sequence.
            sparse_index: The sparse index containing the reference sequence.

        Returns:
            The encoded initial anchor as bytes, or None if no suitable anchor is found.
        """
        ascii_ref_seq = sparse_index.ascii_ref_seq
        ref_seq_length = len(ascii_ref_seq)
        if not JdnaSeqCodec._can_encode_initial_anchor(
            ascii_seq, ascii_ref_seq, ref_seq_length
        ):
            return None

        # Rank sparse-index votes, then verify each complete candidate.
        votes = JdnaSeqCodec._initial_anchor_votes(ascii_seq, sparse_index)
        candidates = sorted(
            votes,
            key=lambda item: (
                -votes[item],
                abs(item[1] - int(item[0])),
                item[0],
                item[1],
            ),
        )[: JdnaSeqCodec._GLOBAL_CANDIDATES]
        literal_cost = (
            1 + len(JdnaSeqCodec._varint(len(ascii_seq))) + (len(ascii_seq) + 1) // 2
        )
        for reverse, start in candidates:
            encoder = (
                JdnaSeqCodec._encode_reverse_initial_anchor
                if reverse
                else JdnaSeqCodec._encode_forward_initial_anchor
            )
            encoded = encoder(ascii_seq, ascii_ref_seq, start, literal_cost)
            if encoded is not None:
                return encoded
        return None

    @staticmethod
    def _can_encode_initial_anchor(
        ascii_seq: bytes, ascii_ref_seq: bytes, ref_seq_length: int
    ) -> bool:
        """Check whether a target is eligible for a whole-sequence anchor."""
        return (
            len(ascii_seq) >= JdnaSeqCodec._GLOBAL_SEED
            and len(ascii_seq) <= ref_seq_length
            and len(ascii_seq) <= JdnaSeqCodec._BLOCK_SIZE
            and ascii_seq[: JdnaSeqCodec._SEED] != ascii_ref_seq[: JdnaSeqCodec._SEED]
            and ascii_seq[1 : JdnaSeqCodec._SEED + 1]
            != ascii_ref_seq[1 : JdnaSeqCodec._SEED + 1]
        )

    @staticmethod
    def _encode_reverse_initial_anchor(
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        start: int,
        literal_cost: int,
    ) -> bytes | None:
        """Encode a verified reverse-complement whole-sequence match."""
        ref_pos = start - len(ascii_seq)
        if ref_pos < 0 or start > len(ascii_ref_seq):
            return None
        if (
            ascii_ref_seq[ref_pos:start].translate(JdnaSeqCodec._COMPLEMENT)[::-1]
            != ascii_seq
        ):
            return None
        records = bytearray()
        JdnaSeqCodec._write_copy(records, 0, ref_pos, len(ascii_seq), reverse=True)
        return bytes(records) if len(records) < literal_cost else None

    @staticmethod
    def _encode_forward_initial_anchor(
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        start: int,
        literal_cost: int,
    ) -> bytes | None:
        """Encode a verified forward circular whole-sequence match."""
        # A circular match may need two copies, one on each side of the origin.
        first_length = min(len(ascii_seq), len(ascii_ref_seq) - start)
        if ascii_seq[:first_length] != ascii_ref_seq[start : start + first_length]:
            return None
        if ascii_seq[first_length:] != ascii_ref_seq[: len(ascii_seq) - first_length]:
            return None
        records = bytearray((0,))
        records.extend(JdnaSeqCodec._varint(2 * start))
        records.extend(JdnaSeqCodec._varint(first_length))
        if first_length < len(ascii_seq):
            records.append(0)
            records.extend(JdnaSeqCodec._varint(2 * (start + first_length) - 1))
            records.extend(JdnaSeqCodec._varint(len(ascii_seq) - first_length))
        return bytes(records) if len(records) < literal_cost else None

    @staticmethod
    def _encode_records(
        ascii_seq: bytes,
        ascii_ref_seq: bytes,
        sparse_index: SparseIndex | None = None,
    ) -> bytes:
        """Encode baseline ODI records, retaining reference position across blocks.

        Args:
            ascii_seq: Normalized target sequence.
            ascii_ref_seq: Normalized reference sequence.
            sparse_index: Optional reference index shared across targets.

        Returns:
            Packed match and literal records before gzip compression.
        """
        return RecordEncoder(
            ascii_seq, ascii_ref_seq, sparse_index, codec=JdnaSeqCodec
        ).encode()

    @staticmethod
    def _decode_copy(
        reader: RecordReader,
        ascii_ref_seq: bytes,
        output: bytearray,
        ref_cursor: int,
        *,
        reverse: bool,
    ) -> int:
        """Decode a copy operation from the reference sequence.

        Raises:
            ValueError: If the copy length is invalid or outside the reference.
        """
        # Decode the copy operation by first reading the encoded delta and length from the record reader.
        encoded_delta = reader.integer()
        delta = (
            encoded_delta // 2 if encoded_delta % 2 == 0 else -(encoded_delta // 2) - 1
        )
        length = reader.integer()
        # Calculate the absolute position in the reference sequence based on the delta and the current reference cursor.
        position = ref_cursor + delta
        if not length or length > reader.decoded_length - len(output):
            raise ValueError("Invalid copy length")
        if position < 0 or position + length > len(ascii_ref_seq):
            raise ValueError("Copy outside reference")
        copied = ascii_ref_seq[position : position + length]
        output.extend(
            copied.translate(JdnaSeqCodec._COMPLEMENT)[::-1] if reverse else copied
        )
        return position + length

    @staticmethod
    def _decode_text(
        reader: RecordReader,
        output: bytearray,
        remaining: int,
        is_run: bool,
    ) -> None:
        """Decode a text operation from the payload.

        Raises:
            ValueError: If the text length is invalid or contains invalid symbols.
        """
        length = reader.integer()
        if not length or length > remaining:
            raise ValueError("Invalid record length")
        if is_run:
            symbol = reader.read(1)[0]
            if symbol >= len(JdnaSeqCodec._DECODE_CODES):
                raise ValueError("Invalid run symbol")
            output.extend(bytes((JdnaSeqCodec._DECODE_CODES[symbol],)) * length)
            return
        # Unpack two nucleotide codes per byte and validate odd-length padding.
        packed_length = (length + 1) // 2
        for offset in range(0, packed_length, JdnaSeqCodec._CHUNK_SIZE // 2):
            packed = reader.read(
                min(JdnaSeqCodec._CHUNK_SIZE // 2, packed_length - offset)
            )
            symbols = binascii.hexlify(packed).translate(JdnaSeqCodec._HEX_LITERAL)
            if length % 2 and offset + len(packed) == packed_length:
                if packed[-1] & 15:
                    raise ValueError("Invalid literal padding")
                symbols = symbols[:-1]
            output.extend(symbols)

    @staticmethod
    def _decode_records(
        payload: bytes, ascii_ref_seq: bytes, decoded_length: int
    ) -> bytes:
        """Decode a sequence of records from the payload.

        Raises:
            ValueError: If any record is invalid or the decoded length does not match.
        """
        reader = RecordReader(payload, decoded_length, codec=JdnaSeqCodec)
        output = bytearray()
        ref_cursor = 0
        while opcode_bytes := reader.read(1, allow_eof=True):
            opcode = opcode_bytes[0]
            remaining = decoded_length - len(output)
            # Opcodes select forward/reverse copy, substitution, literal or run.
            if opcode in (0, 4):
                ref_cursor = JdnaSeqCodec._decode_copy(
                    reader, ascii_ref_seq, output, ref_cursor, reverse=opcode == 4
                )
            elif opcode == 1:
                symbol = reader.read(1)[0]
                if symbol >= len(JdnaSeqCodec._DECODE_CODES) or ref_cursor >= len(
                    ascii_ref_seq
                ):
                    raise ValueError("Invalid SNP record")
                if not remaining:
                    raise ValueError("SNP exceeds decoded length")
                output.append(JdnaSeqCodec._DECODE_CODES[symbol])
                ref_cursor += 1
            elif opcode in (2, 3):
                JdnaSeqCodec._decode_text(reader, output, remaining, opcode == 3)
            else:
                raise ValueError("Unknown record opcode")
        if len(output) != decoded_length:
            raise ValueError("Decoded length does not match frame")
        return bytes(output)

    @staticmethod
    def _unpack_frame(
        frame: bytes, limit: int | None
    ) -> tuple[int, bytes, bytes, bytes]:
        """Unpack a JDNA frame into its components.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is truncated, has an invalid header, length, or checksum.
        """
        if not isinstance(frame, bytes):
            raise TypeError("Sequence frames must be bytes")
        JdnaSeqCodec._check_limit(limit)
        if len(frame) < JdnaSeqCodec._HEADER.size + JdnaSeqCodec._CHECKSUM_SIZE:
            raise ValueError("Truncated JDNA frame")
        # Validate the frame header and checksum before exposing its metadata.
        magic, version, mode, length, payload_length, digest, ref_digest = (
            JdnaSeqCodec._HEADER.unpack_from(frame)
        )
        if (
            magic != JdnaSeqCodec.CODEC_ID.value.to_bytes(4, "big")
            or version != 1
            or mode != 1
        ):
            raise ValueError("Unsupported JDNA frame")
        if (
            len(frame)
            != JdnaSeqCodec._HEADER.size + payload_length + JdnaSeqCodec._CHECKSUM_SIZE
        ):
            raise ValueError("Invalid JDNA frame length")
        if (
            hashlib.sha256(frame[: -JdnaSeqCodec._CHECKSUM_SIZE]).digest()
            != frame[-JdnaSeqCodec._CHECKSUM_SIZE :]
        ):
            raise ValueError("Invalid JDNA frame checksum")
        if limit is not None and length > limit:
            raise ValueError("Decoded length exceeds limit")
        return (
            length,
            digest,
            ref_digest,
            frame[JdnaSeqCodec._HEADER.size : -JdnaSeqCodec._CHECKSUM_SIZE],
        )

    @classmethod
    def _encode_many(
        cls,
        seqs: list[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> list[bytes]:
        """Encode independent frames against one required reference.

        Args:
            seqs: Target sequences in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            filter_gaps: Remove target gaps before encoding.

        Returns:
            One JDNA frame per target.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If the reference is absent or symbols are invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        if ref_seq is None:
            raise ValueError("A reference is required")
        # Reuse the normalized reference and its sparse index across the batch.
        ascii_ref_seq = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(ascii_ref_seq).digest()
        sparse_index = SparseIndex(ascii_ref_seq, codec=JdnaSeqCodec)
        frames = []
        for sequence in seqs:
            ascii_seq = JdnaSeqCodec._normalize(sequence, filter_gaps)
            # Compute the digest of the normalized target sequence for inclusion in the header.
            payload = gzip.compress(
                JdnaSeqCodec._encode_records(ascii_seq, ascii_ref_seq, sparse_index),
                compresslevel=6,
                mtime=0,
            )
            header = JdnaSeqCodec._HEADER.pack(
                cls.CODEC_ID.value.to_bytes(4, "big"),
                1,
                1,
                len(ascii_seq),
                len(payload),
                hashlib.sha256(ascii_seq).digest(),
                ref_digest,
            )
            content = header + payload
            frames.append(content + hashlib.sha256(content).digest())
        return frames

    @classmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode frames with the exact reference used during encoding.

        Args:
            seqs: Independent frames in output order.
            ref_seq: Reference sequence, which may be empty but not absent.
            max_decoded_length: Optional maximum decoded size per frame.

        Returns:
            Normalized sequences.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If a limit, reference, frame or decoded content is invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("Sequences must be a list")
        JdnaSeqCodec._check_limit(max_decoded_length)
        if ref_seq is None:
            raise ValueError("A reference is required")
        ascii_ref_seq = JdnaSeqCodec._normalize(ref_seq)
        ref_digest = hashlib.sha256(ascii_ref_seq).digest()
        result = []
        for frame in seqs:
            length, digest, expected_ref, payload = JdnaSeqCodec._unpack_frame(
                frame, max_decoded_length
            )
            if ref_digest != expected_ref:
                raise ValueError("Reference digest does not match frame")
            decoded = JdnaSeqCodec._decode_records(payload, ascii_ref_seq, length)
            if hashlib.sha256(decoded).digest() != digest:
                raise ValueError("Decoded sequence digest does not match frame")
            result.append(decoded.decode("ascii"))
        return result

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Inspect checked frame metadata without decoding its payload.

        Args:
            encoded_seq: JDNA frame to inspect.

        Returns:
            Unverified sequence and reference identities and declared length.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is invalid.
        """
        length, digest, ref_digest, _ = JdnaSeqCodec._unpack_frame(encoded_seq, None)
        return SeqInfo(
            codec_id=cls.CODEC_ID,
            codec_version=1,
            encoded_size=len(encoded_seq),
            decoded_size=length,
            shape=(length,),
            is_lossless=True,
            seq_hash=digest[:16],
            checksum=encoded_seq[-JdnaSeqCodec._CHECKSUM_SIZE :],
            dependencies=(ref_digest[:16],),
            block_count=1,
            has_index=False,
            ref_based=True,
            ref_seq_hash=ref_digest[:16],
        )

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect declared frame metadata without decoding the sequence.

        Args:
            encoded_seq: Complete JDNA frame.
            decode: Accepted for interface consistency; metadata is in the frame.

        Returns:
            Unverified metadata declared by the structurally checked frame.

        Raises:
            TypeError: If the frame or decode flag has an invalid type.
            ValueError: If the frame is malformed.
        """
        if not isinstance(decode, bool):
            raise TypeError("decode must be a boolean")
        return JdnaSeqCodec.get_seq_info(encoded_seq)

    @classmethod
    def get_ref_seq_id(cls, encoded_seq: bytes) -> UUID | None:
        """Return the unverified reference identity declared by a checked frame.

        Args:
            encoded_seq: JDNA frame to inspect.

        Returns:
            The reference identity.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is invalid.
        """
        return cls.get_seq_info(encoded_seq).ref_seq_id
