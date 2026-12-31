"""Provide DnaCompactSeqCodec, an independently framed DNA-COMPACT compressor."""

# Keep the codec's tightly coupled frame and arithmetic-coding implementation together.
# pylint: disable=too-many-lines

from __future__ import annotations

import hashlib
import operator
import struct
from dataclasses import dataclass, field
from typing import NamedTuple
from uuid import UUID

from gen_epix.biocodec.seq.base import SeqCodec
from gen_epix.biocodec.seq.enum import RefSeqMode, SeqCodecId
from gen_epix.biocodec.seq.seq_codec_spec import NUCLEOTIDE_ALPHABETS, SeqCodecSpec
from gen_epix.biocodec.seq.seq_info import SeqInfo


class DnaCompactSeqCodec(SeqCodec):
    """Encapsulates the independent DNA-COMPACT-based codec.

    Its reference-free and reference-based list APIs use an independent,
    versioned representation. The implementation is based on Li P, Wang S,
    Kim J, Xiong H, Ohno-Machado L, et al. (2013), DNA-COMPACT: DNA COMpression
    Based on a Pattern-Aware Contextual Modeling Technique, PLoS ONE 8(11),
    e80377, doi:10.1371/journal.pone.0080377.

    The tool was developed independently based on the publication, and the
    compressed format is not compatible with the original tool.
    """

    CODEC_ID = SeqCodecId.DNA_COMPACT
    SPEC = SeqCodecSpec.for_framed_codec(
        codec_id=CODEC_ID,
        write_version=1,
        supported_alphabets=NUCLEOTIDE_ALPHABETS,
        ref_seq_mode=RefSeqMode.OPTIONAL,
    )

    _VERSION = 1
    _REF_FREE = 0
    _REF_BASED = 1
    _ZERO_DIGEST = bytes(32)
    _HEADER = struct.Struct(">4sBBQQ32s32s")
    _CHECKSUM_SIZE = hashlib.sha256().digest_size
    _MIN_MATCH_LENGTH = 12
    _WINDOW_SIZE = 4096
    _COMPLEMENT = bytes.maketrans(b"acgtryswkmbdhvn", b"tgcayrswmkvhdbn")
    _IUPAC = frozenset(b"acgturyswkmbdhvn")
    _CODER_HALF = 1 << 31
    _CODER_QUARTER = 1 << 30
    _CODER_THREE_QUARTERS = 3 << 30
    _PROBABILITY_TOTAL = 4096
    _PAYLOAD_COUNT = struct.Struct(">Q")
    _PAYLOAD_LITERAL = struct.Struct(">BQ")
    _PAYLOAD_MATCH = struct.Struct(">BQQ")
    _INVALID_MATCH_RECORD_MESSAGE = "Invalid match record"
    _CONTEXT_SLOTS = 4096
    _CONTEXT_HISTORY_MASK = (1 << 128) - 1
    _RUN_FEATURES = (
        (0,) * 256,
        tuple((length + 1) * 4096 // (length + 2) - 2048 for length in range(256)),
        tuple(4096 // (length + 2) - 2048 for length in range(256)),
    )
    _CONTEXT_MASKS = tuple(
        (1 << (8 * order)) - 1 for order in (1, 2, 4, 6, 8, 10, 11, 12, 13, 14, 16)
    ) + (
        0x00F0F0F0,
        0xF0F0F0F0,
        0x00F8F8F8,
        0xF8F8F8F8,
        0x00E0E0E0,
        0xE0E0E0E0,
        0x00F0F0FE,
        0xAAAAAAAA,
        0xF00F00FA,
        0xF000F0FD,
        0xF0000F00,
    )

    class _Frame(NamedTuple):
        """Represents a validated frame and its expected decoded content."""

        decoded_length: int
        decoded_digest: bytes
        payload: bytes
        mode: int
        ref_seq_digest: bytes

    class _Literal(NamedTuple):
        """Represent unmatched normalized sequence data."""

        data: bytes

    class _Match(NamedTuple):
        """Represent an exact match in a previously available sequence."""

        position: int
        length: int
        reverse: bool

    @dataclass
    class _Encoder:
        """Hold the mutable state of one binary arithmetic encoder."""

        low: int = 0
        high: int = (1 << 32) - 1
        pending: int = 0
        output: bytearray = field(default_factory=bytearray)
        byte: int = 0
        bit_count: int = 0
        finished: bool = False

    @dataclass
    class _Decoder:
        """Hold the mutable state of one binary arithmetic decoder."""

        payload: bytes
        value: int
        bit_offset: int = 32
        low: int = 0
        high: int = (1 << 32) - 1

    @dataclass
    class _ContextModel:
        """Hold independent adaptive state for a contextual bit model."""

        zero_counts: list[int]
        one_counts: list[int]
        last_bits: bytearray
        run_lengths: bytearray
        estimates: list[int]
        weights: list[int]
        history: int = 0

    class _ContextPrediction(NamedTuple):
        """Capture a prediction and its context before observing a bit."""

        probability_zero: int
        slots: list[int]
        features: list[int]

    class _PayloadReader(NamedTuple):
        """Group the decoder and validation state for a payload."""

        decoder: DnaCompactSeqCodec._Decoder
        encoder: DnaCompactSeqCodec._Encoder
        model: DnaCompactSeqCodec._ContextModel

    @classmethod
    def estimate_encoded_size(
        cls, seq: str, ref_seq: str | None = None, filter_gaps: bool = False
    ) -> int:
        """Estimate frame bytes using uncompressed length and framing overhead.

        Raises:
            TypeError: If an input has an invalid type.
            ValueError: If a sequence contains an unsupported symbol.
        """
        cls._encode_many([], ref_seq, filter_gaps)
        normalized = cls._normalize_sequence(seq, filter_gaps)
        return cls._HEADER.size + cls._CHECKSUM_SIZE + len(normalized)

    @classmethod
    def _encode_many(
        cls,
        seqs: list[str],
        ref_seq: str | None = None,
        filter_gaps: bool = False,
    ) -> list[bytes]:
        """Compress sequences independently, optionally against one reference.

        Args:
            seqs: DNA/RNA IUPAC strings to encode, in their original order.
            ref_seq: Independent reference, or None for reference-free encoding.
                References cannot contain gaps.
            filter_gaps: Remove dashes from target sequences before encoding.

        Returns:
            One versioned frame per input sequence.

        Raises:
            TypeError: If an input has an unsupported type.
            ValueError: If a sequence contains an unsupported symbol.
        """
        if not isinstance(seqs, list):
            raise TypeError("seqs must be a list")
        if not isinstance(filter_gaps, bool):
            raise TypeError("filter_gaps must be a boolean")
        normalized_ref_seq = (
            None if ref_seq is None else cls._normalize_sequence(ref_seq, False)
        )
        frames = []
        for seq in seqs:
            normalized = cls._normalize_sequence(seq, filter_gaps)
            records = cls._encode_matches(normalized, normalized_ref_seq)
            payload = cls._encode_payload(records)
            frames.append(cls._pack_frame(normalized, payload, normalized_ref_seq))
        return frames

    @classmethod
    def _decode_many(
        cls,
        seqs: list[bytes],
        ref_seq: str | None = None,
        max_decoded_length: int | None = None,
    ) -> list[str]:
        """Decode and validate independent sequence frames.

        Args:
            seqs: Frames to decode, in their original order.
            ref_seq: Independent reference sequence, or None for reference-free
                frames. Reference sequences may not contain gaps.
            max_decoded_length: Maximum decoded bytes permitted for each frame,
                or None for no maximum. Supply a limit for untrusted frames.

        Returns:
            The normalized lowercase DNA/RNA strings.

        Raises:
            TypeError: If an input has an unsupported type.
            ValueError: If a limit, reference sequence, frame or decoded sequence
                is invalid.
        """
        if not isinstance(seqs, list):
            raise TypeError("seqs must be a list")
        if max_decoded_length is not None and not cls._is_nonnegative_integer(
            max_decoded_length
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        normalized_ref_seq = (
            None if ref_seq is None else cls._normalize_sequence(ref_seq, False)
        )
        decoded_seqs = []
        for seq in seqs:
            if not isinstance(seq, bytes):
                raise TypeError("Sequence frames must be bytes")
            frame = cls._unpack_frame(seq, max_decoded_length, normalized_ref_seq)
            decoded_seq = cls._decode_payload(
                frame.payload, frame.decoded_length, normalized_ref_seq
            )
            if not cls._IUPAC.issuperset(decoded_seq):
                raise ValueError("Decoded sequence contains invalid IUPAC symbols")
            if hashlib.sha256(decoded_seq).digest() != frame.decoded_digest:
                raise ValueError("Decoded sequence digest does not match the frame")
            decoded_seqs.append(decoded_seq.decode("ascii"))
        return decoded_seqs

    @classmethod
    def get_seq_info(cls, encoded_seq: bytes) -> SeqInfo:
        """Inspect declared frame metadata without decoding its sequence.

        This checks the frame structure and checksum, but not the payload,
        decoded sequence, or reference sequence identity. The returned metadata
        is untrusted and must not replace full decompression before persistence.

        Args:
            encoded_seq: Complete versioned sequence frame.

        Returns:
            Unverified metadata declared by the frame.

        Raises:
            TypeError: If the frame is not bytes.
            ValueError: If the frame is invalid.
        """
        if not isinstance(encoded_seq, bytes):
            raise TypeError("Sequence frame must be bytes")
        parsed = cls._inspect_frame(encoded_seq, None)
        ref_seq_hash = (
            parsed.ref_seq_digest[:16] if parsed.mode == cls._REF_BASED else None
        )
        return SeqInfo(
            codec_id=cls.CODEC_ID,
            codec_version=1,
            encoded_size=len(encoded_seq),
            decoded_size=parsed.decoded_length,
            shape=(parsed.decoded_length,),
            is_lossless=True,
            seq_hash=parsed.decoded_digest[:16],
            checksum=encoded_seq[-cls._CHECKSUM_SIZE :],
            dependencies=() if ref_seq_hash is None else (ref_seq_hash,),
            block_count=1,
            has_index=False,
            ref_based=parsed.mode == cls._REF_BASED,
            ref_seq_hash=ref_seq_hash,
        )

    @staticmethod
    def get_info(encoded_seq: bytes, decode: bool = False) -> SeqInfo:
        """Inspect declared frame metadata without decoding the sequence.

        Args:
            encoded_seq: Complete DNA-COMPACT frame.
            decode: Accepted for interface consistency; metadata is in the frame.

        Returns:
            Unverified metadata declared by the structurally checked frame.

        Raises:
            TypeError: If the frame or decode flag has an invalid type.
            ValueError: If the frame is malformed.
        """
        if not isinstance(decode, bool):
            raise TypeError("decode must be a boolean")
        return DnaCompactSeqCodec.get_seq_info(encoded_seq)

    @classmethod
    def get_ref_seq_id(cls, encoded_seq: bytes) -> UUID | None:
        """Return the unverified reference identifier declared by a checked encoded sequence.

        Args:
            encoded_seq: Complete versioned sequence frame.

        Returns:
            Unverified reference identifier declared by the encoded sequence, or None.

        Raises:
            TypeError: If the encoded sequence is not bytes.
            ValueError: If the encoded sequence is malformed or unsupported.
        """
        return cls.get_seq_info(encoded_seq).ref_seq_id

    @classmethod
    def _normalize_sequence(cls, seq: str, filter_gaps: bool) -> bytes:
        """Normalize and validate an ASCII DNA/RNA IUPAC sequence.

        Raises:
            TypeError: If the input is not a string.
            ValueError: If the input contains an unsupported symbol.
        """
        if not isinstance(seq, str):
            raise TypeError("DNA/RNA sequences must be strings")
        try:
            normalized = seq.encode("ascii").lower()
        except UnicodeEncodeError as error:
            raise ValueError("Sequence contains invalid IUPAC symbols") from error
        if filter_gaps:
            normalized = normalized.replace(b"-", b"")
        if not cls._IUPAC.issuperset(normalized):
            raise ValueError("Sequence contains invalid IUPAC symbols")
        return normalized

    @classmethod
    def _create_context_model(cls) -> DnaCompactSeqCodec._ContextModel:
        """Create a fresh context model with independent initialized state."""
        size = len(cls._CONTEXT_MASKS) * cls._CONTEXT_SLOTS
        return cls._ContextModel(
            zero_counts=[1] * size,
            one_counts=[1] * size,
            last_bits=bytearray(size),
            run_lengths=bytearray(size),
            estimates=[2048] * size,
            weights=[64] * (len(cls._CONTEXT_MASKS) * 3) + [0],
        )

    @staticmethod
    def _divide_toward_zero(numerator: int, denominator: int) -> int:
        """Divide signed integers toward zero when the denominator is positive."""
        if numerator < 0:
            return -((-numerator) // denominator)
        return numerator // denominator

    @classmethod
    def _get_context_slots(cls, history: int) -> list[int]:
        """Fold each masked history into its own 12-bit slot range."""
        # An all-zero history selects the first slot of every context range.
        if history == 0:
            return list(
                range(
                    0, cls._CONTEXT_SLOTS * len(cls._CONTEXT_MASKS), cls._CONTEXT_SLOTS
                )
            )
        slots = []
        stride = cls._CONTEXT_SLOTS
        slot_mask = stride - 1
        offset = 0
        for mask in cls._CONTEXT_MASKS:
            folded = history & mask
            if mask >= 1 << 48:
                folded ^= folded >> 96
                folded ^= folded >> 48
            folded ^= folded >> 24
            folded ^= folded >> 12
            slots.append(offset + (folded & slot_mask))
            offset += stride
        return slots

    @classmethod
    def _predict_context(
        cls, model: DnaCompactSeqCodec._ContextModel
    ) -> DnaCompactSeqCodec._ContextPrediction:
        """Predict the next bit without changing the model state."""
        slots = cls._get_context_slots(model.history)
        features: list[int] = []
        # The paper does not define the three map tables or collisions.
        # These run, count and recency estimators are deterministic substitutes.
        for slot in slots:
            features.append(
                cls._RUN_FEATURES[model.last_bits[slot]][model.run_lengths[slot]]
            )
            # Both counts stay positive and their sum stays below 1024.
            zeros = model.zero_counts[slot]
            features.append(zeros * 4096 // (zeros + model.one_counts[slot]) - 2048)
            estimate = model.estimates[slot]
            if estimate < 1:
                estimate = 1
            elif estimate > 4095:
                estimate = 4095
            features.append(estimate - 2048)

        # The paper omits mixer initialization and update details. Use
        # a fixed-point rational sigmoid and bounded online updates instead.
        weighted_sum = sum(map(operator.mul, model.weights, features))
        # The final weight is the bias, not a feature coefficient.
        score = model.weights[-1] + cls._divide_toward_zero(weighted_sum, 4096)
        probability_zero = 2048 + cls._divide_toward_zero(
            2048 * score, 8192 + abs(score)
        )
        return cls._ContextPrediction(
            max(1, min(4095, probability_zero)), slots, features
        )

    @classmethod
    def _update_context(
        cls,
        model: DnaCompactSeqCodec._ContextModel,
        prediction: DnaCompactSeqCodec._ContextPrediction,
        bit: int,
    ) -> None:
        """Update a model after coding the bit associated with its prediction.

        Raises:
            ValueError: If the observed bit is not an integer zero or one.
        """
        if not cls._is_nonnegative_integer(bit) or bit not in (0, 1):
            raise ValueError("Context model requires an integer bit")
        for slot in prediction.slots:
            cls._update_context_slot(model, slot, bit)

        # Adjust mixer weights after updating each context's observations.
        cls._update_context_weights(model, prediction, bit)
        model.history = ((model.history << 1) | bit) & cls._CONTEXT_HISTORY_MASK

    @classmethod
    def _update_context_slot(
        cls, model: DnaCompactSeqCodec._ContextModel, slot: int, bit: int
    ) -> None:
        """Update one context's counts, run length, and probability estimate."""
        if bit == 0:
            model.zero_counts[slot] += 1
        else:
            model.one_counts[slot] += 1
        if model.zero_counts[slot] + model.one_counts[slot] >= 1024:
            model.zero_counts[slot] = (model.zero_counts[slot] + 1) // 2
            model.one_counts[slot] = (model.one_counts[slot] + 1) // 2
        if model.last_bits[slot] == bit + 1:
            model.run_lengths[slot] = min(255, model.run_lengths[slot] + 1)
        else:
            model.last_bits[slot] = bit + 1
            model.run_lengths[slot] = 1
        model.estimates[slot] = (7 * model.estimates[slot] + 4096 * (bit == 0)) // 8

    @classmethod
    def _update_context_weights(
        cls,
        model: DnaCompactSeqCodec._ContextModel,
        prediction: DnaCompactSeqCodec._ContextPrediction,
        bit: int,
    ) -> None:
        """Adjust mixer weights from the prediction error."""
        error = 4096 * (bit == 0) - prediction.probability_zero
        model.weights[-1] = max(
            -32768, min(32768, model.weights[-1] + cls._divide_toward_zero(error, 128))
        )
        for index, feature in enumerate(prediction.features):
            product = error * feature
            # Divide by 4096 * 128 toward zero, including negative products.
            adjustment = product >> 19 if product >= 0 else -((-product) >> 19)
            model.weights[index] = cls._clip_context_weight(
                model.weights[index] + adjustment
            )

    @staticmethod
    def _clip_context_weight(weight: int) -> int:
        """Keep a mixer coefficient within its signed fixed-point limits."""
        return max(-32768, min(32768, weight))

    @classmethod
    def _validate_probability(cls, probability_zero: int) -> None:
        """Reject probabilities outside the supported integer range.

        Raises:
            ValueError: If the probability is not an integer from 1 to 4095.
        """
        if (
            not cls._is_nonnegative_integer(probability_zero)
            or not 1 <= probability_zero < cls._PROBABILITY_TOTAL
        ):
            raise ValueError("Probability must be an integer between 1 and 4095")

    @staticmethod
    def _write_coder_bit(encoder: DnaCompactSeqCodec._Encoder, bit: int) -> None:
        """Append one bit, flushing completed bytes most significant bit first."""
        encoder.byte = (encoder.byte << 1) | bit
        encoder.bit_count += 1
        if encoder.bit_count == 8:
            encoder.output.append(encoder.byte)
            encoder.byte = 0
            encoder.bit_count = 0

    @classmethod
    def _emit_coder_bit(cls, encoder: DnaCompactSeqCodec._Encoder, bit: int) -> None:
        """Emit a resolved bit and all deferred opposite bits."""
        cls._write_coder_bit(encoder, bit)
        while encoder.pending:
            cls._write_coder_bit(encoder, 1 - bit)
            encoder.pending -= 1

    @classmethod
    def _encode_coder_bit(
        cls, encoder: DnaCompactSeqCodec._Encoder, bit: int, probability_zero: int
    ) -> None:
        """Encode one bit using the supplied fixed-point probability.

        Raises:
            ValueError: If the bit or probability is invalid, or the encoder
                has already been finalized.
        """
        if encoder.finished:
            raise ValueError("Arithmetic encoder is already finalized")
        if not cls._is_nonnegative_integer(bit) or bit not in (0, 1):
            raise ValueError("Arithmetic coding requires an integer bit")
        cls._validate_probability(probability_zero)
        width = encoder.high - encoder.low + 1
        split = encoder.low + width * probability_zero // cls._PROBABILITY_TOTAL - 1
        if bit == 0:
            encoder.high = split
        else:
            encoder.low = split + 1

        # The paper does not define the binary coder's interval,
        # rounding or termination; these are independent format choices.
        while True:
            if encoder.high < cls._CODER_HALF:
                cls._emit_coder_bit(encoder, 0)
            elif encoder.low >= cls._CODER_HALF:
                cls._emit_coder_bit(encoder, 1)
                encoder.low -= cls._CODER_HALF
                encoder.high -= cls._CODER_HALF
            elif (
                encoder.low >= cls._CODER_QUARTER
                and encoder.high < cls._CODER_THREE_QUARTERS
            ):
                encoder.pending += 1
                encoder.low -= cls._CODER_QUARTER
                encoder.high -= cls._CODER_QUARTER
            else:
                break
            encoder.low <<= 1
            encoder.high = (encoder.high << 1) | 1

    @classmethod
    def _finish_coder(cls, encoder: DnaCompactSeqCodec._Encoder) -> bytes:
        """Finalize one encoder with padding and decoder lookahead.

        Raises:
            ValueError: If the encoder has already been finalized.
        """
        if encoder.finished:
            raise ValueError("Arithmetic encoder is already finalized")
        encoder.pending += 1
        cls._emit_coder_bit(encoder, int(encoder.low >= cls._CODER_QUARTER))
        if encoder.bit_count:
            encoder.output.append(encoder.byte << (8 - encoder.bit_count))
        encoder.output.extend(bytes(4))
        encoder.finished = True
        return bytes(encoder.output)

    @classmethod
    def _start_coder(cls, payload: bytes) -> DnaCompactSeqCodec._Decoder:
        """Initialize a decoder from the first 32 bits of its payload.

        Raises:
            ValueError: If the payload is not bytes or lacks decoder lookahead.
        """
        if not isinstance(payload, bytes) or len(payload) < 4:
            raise ValueError("Truncated or invalid arithmetic-coded payload")
        return cls._Decoder(payload=payload, value=int.from_bytes(payload[:4], "big"))

    @staticmethod
    def _read_coder_bit(decoder: DnaCompactSeqCodec._Decoder) -> int:
        """Read one bit of decoder lookahead.

        Raises:
            ValueError: If the payload does not contain another bit.
        """
        if decoder.bit_offset >= len(decoder.payload) * 8:
            raise ValueError("Truncated arithmetic-coded payload")
        bit = (
            decoder.payload[decoder.bit_offset // 8] >> (7 - decoder.bit_offset % 8)
        ) & 1
        decoder.bit_offset += 1
        return bit

    @classmethod
    def _decode_coder_bit(
        cls, decoder: DnaCompactSeqCodec._Decoder, probability_zero: int
    ) -> int:
        """Decode one bit using the supplied fixed-point probability.

        Raises:
            ValueError: If the probability is invalid or the payload is truncated.
        """
        cls._validate_probability(probability_zero)
        width = decoder.high - decoder.low + 1
        split = decoder.low + width * probability_zero // cls._PROBABILITY_TOTAL - 1
        if decoder.value <= split:
            bit = 0
            decoder.high = split
        else:
            bit = 1
            decoder.low = split + 1

        while True:
            if decoder.high < cls._CODER_HALF:
                offset = 0
            elif decoder.low >= cls._CODER_HALF:
                offset = cls._CODER_HALF
            elif (
                decoder.low >= cls._CODER_QUARTER
                and decoder.high < cls._CODER_THREE_QUARTERS
            ):
                offset = cls._CODER_QUARTER
            else:
                break
            decoder.low = (decoder.low - offset) << 1
            decoder.high = ((decoder.high - offset) << 1) | 1
            decoder.value = ((decoder.value - offset) << 1) | cls._read_coder_bit(
                decoder
            )
        return bit

    @classmethod
    def _write_payload_bytes(
        cls,
        encoder: DnaCompactSeqCodec._Encoder,
        model: DnaCompactSeqCodec._ContextModel,
        data: bytes,
    ) -> None:
        """Encode bytes in the shared adaptive context."""
        for byte in data:
            for shift in range(7, -1, -1):
                bit = (byte >> shift) & 1
                prediction = cls._predict_context(model)
                cls._encode_coder_bit(encoder, bit, prediction.probability_zero)
                cls._update_context(model, prediction, bit)

    @classmethod
    def _read_payload_byte(cls, reader: DnaCompactSeqCodec._PayloadReader) -> int:
        """Decode one byte and simultaneously reproduce its canonical encoding."""
        value = 0
        for _ in range(8):
            prediction = cls._predict_context(reader.model)
            bit = cls._decode_coder_bit(reader.decoder, prediction.probability_zero)
            cls._encode_coder_bit(reader.encoder, bit, prediction.probability_zero)
            cls._update_context(reader.model, prediction, bit)
            value = (value << 1) | bit
        return value

    @classmethod
    def _read_payload_uint64(cls, reader: DnaCompactSeqCodec._PayloadReader) -> int:
        """Decode an unsigned big-endian 64-bit record field."""
        return int.from_bytes(
            bytes(cls._read_payload_byte(reader) for _ in range(8)), "big"
        )

    @classmethod
    def _encode_payload(
        cls,
        records: list[DnaCompactSeqCodec._Literal | DnaCompactSeqCodec._Match],
    ) -> bytes:
        """Serialize first-pass records into a contextual arithmetic payload.

        Raises:
            ValueError: If a record is malformed or cannot be represented.
        """
        encoder = cls._Encoder()
        model = cls._create_context_model()
        # The paper does not specify record serialization or stream
        # boundaries; these fields define the independent version 1 payload.
        for record in records:
            cls._encode_payload_record(encoder, model, record)
        return cls._PAYLOAD_COUNT.pack(len(records)) + cls._finish_coder(encoder)

    @classmethod
    def _encode_payload_record(
        cls,
        encoder: DnaCompactSeqCodec._Encoder,
        model: DnaCompactSeqCodec._ContextModel,
        record: DnaCompactSeqCodec._Literal | DnaCompactSeqCodec._Match,
    ) -> None:
        """Validate and encode one literal or match record."""
        if isinstance(record, cls._Literal):
            if not isinstance(record.data, bytes) or not record.data:
                raise ValueError("Invalid literal record")
            cls._write_payload_bytes(
                encoder, model, cls._PAYLOAD_LITERAL.pack(0, len(record.data))
            )
            cls._write_payload_bytes(encoder, model, record.data)
            return
        if not isinstance(record, cls._Match):
            raise ValueError("Invalid first-pass record")
        if (
            not cls._is_nonnegative_integer(record.position)
            or not cls._is_nonnegative_integer(record.length)
            or record.position >= 1 << 64
            or not cls._MIN_MATCH_LENGTH <= record.length < 1 << 64
            or not isinstance(record.reverse, bool)
        ):
            raise ValueError(cls._INVALID_MATCH_RECORD_MESSAGE)
        tag = 2 if record.reverse else 1
        cls._write_payload_bytes(
            encoder,
            model,
            cls._PAYLOAD_MATCH.pack(tag, record.position, record.length),
        )

    @classmethod
    def _decode_payload_record(
        cls,
        reader: DnaCompactSeqCodec._PayloadReader,
        output: bytearray,
        expected_length: int,
        ref_seq: bytes | None,
    ) -> None:
        """Decode one bounded literal or match into the reconstructed output.

        Raises:
            ValueError: If the record, its source or its length is invalid.
        """
        tag = cls._read_payload_byte(reader)
        if tag == 0:
            length = cls._read_payload_uint64(reader)
            if length == 0 or length > expected_length - len(output):
                raise ValueError("Invalid literal record length")
            for _ in range(length):
                output.append(cls._read_payload_byte(reader))
        elif tag in (1, 2):
            position = cls._read_payload_uint64(reader)
            length = cls._read_payload_uint64(reader)
            match = cls._Match(position, length, tag == 2)
            output.extend(
                cls._decode_match(match, output, expected_length - len(output), ref_seq)
            )
        else:
            raise ValueError("Unsupported payload record tag")

    @classmethod
    def _decode_payload(
        cls, payload: bytes, expected_length: int, ref_seq: bytes | None
    ) -> bytes:
        """Reconstruct and validate a payload within its framed length.

        The caller must enforce any decoded-length limit before calling this
        method and validate the reconstructed sequence's alphabet and digest.

        Raises:
            ValueError: If the expected length or payload is invalid.
        """
        if not cls._is_nonnegative_integer(expected_length):
            raise ValueError("Expected length must be a non-negative integer")
        if not isinstance(payload, bytes) or len(payload) < cls._PAYLOAD_COUNT.size + 5:
            raise ValueError("Truncated or invalid sequence payload")
        count = cls._PAYLOAD_COUNT.unpack_from(payload)[0]
        if count > expected_length:
            raise ValueError("Payload record count exceeds expected length")
        # Re-encode decoded records to reject noncanonical arithmetic payloads.
        coded = payload[cls._PAYLOAD_COUNT.size :]
        reader = cls._PayloadReader(
            cls._start_coder(coded), cls._Encoder(), cls._create_context_model()
        )
        output = bytearray()
        for _ in range(count):
            cls._decode_payload_record(reader, output, expected_length, ref_seq)
        if len(output) != expected_length:
            raise ValueError("Decoded sequence length does not match the frame")
        if cls._finish_coder(reader.encoder) != coded:
            raise ValueError("Noncanonical or truncated arithmetic payload")
        return bytes(output)

    @classmethod
    def _find_match(
        cls, seq: bytes, position: int, ref_seq: bytes | None
    ) -> DnaCompactSeqCodec._Match | None:
        """Find the best available forward or reverse-complement match."""
        seed = seq[position : position + cls._MIN_MATCH_LENGTH]
        if len(seed) < cls._MIN_MATCH_LENGTH:
            return None

        source = seq if ref_seq is None else ref_seq
        source_end = position if ref_seq is None else len(source)
        source_start = max(0, source_end - cls._WINDOW_SIZE) if ref_seq is None else 0
        best: DnaCompactSeqCodec._Match | None = None
        # The paper does not specify tie-breaking or how to locate an
        # independent contig in its ref_seq. Search the full ref_seq and
        # break ties deterministically as documented in the issue report.
        orientations = (False, True) if ref_seq is None else (False,)

        def find_orientation_match(
            reverse: bool,
        ) -> DnaCompactSeqCodec._Match | None:
            """Find the best match for one sequence orientation."""
            if reverse and b"u" in seed:
                return None
            search_seed = seed.translate(cls._COMPLEMENT)[::-1] if reverse else seed
            found = source.find(search_seed, source_start, source_end)
            best: DnaCompactSeqCodec._Match | None = None
            while found != -1:
                match = cls._extend_match(
                    seq,
                    position,
                    source,
                    (source_start, source_end),
                    cls._Match(found, cls._MIN_MATCH_LENGTH, reverse),
                )
                if best is None or cls._match_rank(match, position) > cls._match_rank(
                    best, position
                ):
                    best = match
                found = source.find(search_seed, found + 1, source_end)
            return best

        for reverse in orientations:
            match = find_orientation_match(reverse)
            if match is not None and (
                best is None
                or cls._match_rank(match, position) > cls._match_rank(best, position)
            ):
                best = match
        return best

    @classmethod
    def _extend_match(
        cls,
        seq: bytes,
        position: int,
        source: bytes,
        source_bounds: tuple[int, int],
        seed_match: DnaCompactSeqCodec._Match,
    ) -> DnaCompactSeqCodec._Match:
        """Extend an exact seed without crossing the available source bounds."""
        source_start, source_end = source_bounds
        length = seed_match.length
        anchor = (
            seed_match.position + length if seed_match.reverse else seed_match.position
        )
        while position + length < len(seq):
            source_index = (
                anchor - length - 1 if seed_match.reverse else anchor + length
            )
            if source_index < source_start or source_index >= source_end:
                break
            symbol = source[source_index]
            if seed_match.reverse:
                if symbol == ord("u"):
                    break
                symbol = cls._COMPLEMENT[symbol]
            if symbol != seq[position + length]:
                break
            length += 1
        start = anchor - length if seed_match.reverse else anchor
        return cls._Match(start, length, seed_match.reverse)

    @staticmethod
    def _match_rank(
        match: DnaCompactSeqCodec._Match, position: int
    ) -> tuple[int, int, int, bool]:
        """Rank matches by length, proximity, source position and orientation."""
        return (
            match.length,
            -abs(match.position - position),
            -match.position,
            not match.reverse,
        )

    @classmethod
    def _encode_matches(
        cls, seq: bytes, ref_seq: bytes | None
    ) -> list[DnaCompactSeqCodec._Literal | DnaCompactSeqCodec._Match]:
        """Split a normalized sequence into literals and exact matches."""
        records: list[DnaCompactSeqCodec._Literal | DnaCompactSeqCodec._Match] = []
        position = 0
        literal_start = 0
        while position < len(seq):
            match = cls._find_match(seq, position, ref_seq)
            if match is None:
                position += 1
                continue
            if literal_start < position:
                records.append(cls._Literal(seq[literal_start:position]))
            records.append(match)
            position += match.length
            literal_start = position
        if literal_start < len(seq):
            records.append(cls._Literal(seq[literal_start:]))
        return records

    @classmethod
    def _decode_matches(
        cls,
        records: list[DnaCompactSeqCodec._Literal | DnaCompactSeqCodec._Match],
        expected_length: int,
        ref_seq: bytes | None,
    ) -> bytes:
        """Reconstruct first-pass records without exceeding the expected length.

        Raises:
            ValueError: If records, source bounds or the reconstructed length
                are invalid.
        """
        if not cls._is_nonnegative_integer(expected_length):
            raise ValueError("Expected length must be a non-negative integer")
        output = bytearray()
        for record in records:
            if isinstance(record, cls._Literal):
                if not isinstance(record.data, bytes) or not record.data:
                    raise ValueError("Invalid literal record")
                if len(record.data) > expected_length - len(output):
                    raise ValueError("Decoded sequence exceeds expected length")
                output.extend(record.data)
                continue
            if not isinstance(record, cls._Match):
                raise ValueError(cls._INVALID_MATCH_RECORD_MESSAGE)
            output.extend(
                cls._decode_match(
                    record, output, expected_length - len(output), ref_seq
                )
            )
        if len(output) != expected_length:
            raise ValueError("Decoded sequence length does not match the frame")
        return bytes(output)

    @staticmethod
    def _is_nonnegative_integer(value: object) -> bool:
        """Check an integer value without accepting Boolean values."""
        return isinstance(value, int) and not isinstance(value, bool) and value >= 0

    @classmethod
    def _decode_match(
        cls,
        record: DnaCompactSeqCodec._Match,
        output: bytearray,
        remaining: int,
        ref_seq: bytes | None,
    ) -> bytes:
        """Validate and reconstruct a single first-pass match.

        Raises:
            ValueError: If the record, source bounds or remaining length is invalid.
        """
        if (
            not cls._is_nonnegative_integer(record.position)
            or not cls._is_nonnegative_integer(record.length)
            or record.length < cls._MIN_MATCH_LENGTH
            or not isinstance(record.reverse, bool)
        ):
            raise ValueError(cls._INVALID_MATCH_RECORD_MESSAGE)
        if record.length > remaining:
            raise ValueError("Decoded sequence exceeds expected length")
        source = output if ref_seq is None else ref_seq
        if record.position + record.length > len(source):
            raise ValueError("Match exceeds available source")
        if ref_seq is None and record.position < max(0, len(output) - cls._WINDOW_SIZE):
            raise ValueError("Match exceeds the sliding window")
        if ref_seq is not None and record.reverse:
            raise ValueError("Reverse match is unsupported with a reference sequence")
        data = bytes(source[record.position : record.position + record.length])
        if record.reverse:
            if b"u" in data:
                raise ValueError("Reverse match contains uracil")
            return data.translate(cls._COMPLEMENT)[::-1]
        return data

    @classmethod
    def _pack_frame(cls, seq: bytes, payload: bytes, ref_seq: bytes | None) -> bytes:
        """Frame a payload with sequence and optional reference identities.

        Args:
            seq: The normalized sequence represented by the payload.
            payload: Codec-specific compressed data.
            ref_seq: The normalized reference, or None for reference-free data.

        Returns:
            A versioned frame with an integrity checksum.
        """
        mode = cls._REF_FREE if ref_seq is None else cls._REF_BASED
        ref_seq_digest = (
            cls._ZERO_DIGEST if ref_seq is None else hashlib.sha256(ref_seq).digest()
        )
        # The paper does not define framing; this independent format is a
        # best-guess design and is not compatible with the original tool.
        header = cls._HEADER.pack(
            cls.CODEC_ID.value.to_bytes(4, "big"),
            cls._VERSION,
            mode,
            len(seq),
            len(payload),
            hashlib.sha256(seq).digest(),
            ref_seq_digest,
        )
        content = header + payload
        return content + hashlib.sha256(content).digest()

    @classmethod
    def _unpack_frame(
        cls, frame: bytes, max_decoded_length: int | None, ref_seq: bytes | None
    ) -> DnaCompactSeqCodec._Frame:
        """Validate a frame and return its payload and decoded-sequence metadata.

        The caller must validate the reconstructed sequence against the returned
        length and digest. A supplied maximum applies before decoded data is allocated.

        Args:
            frame: The complete framed payload.
            max_decoded_length: Maximum decoded length in bytes, or None for no limit.
            ref_seq: The normalized reference sequence, or None for reference-free
                data.

        Returns:
            The validated payload and the expected decoded sequence metadata.

        Raises:
            ValueError: If the limit, frame or supplied reference is invalid.
        """
        parsed = cls._inspect_frame(frame, max_decoded_length)
        if parsed.mode == cls._REF_FREE:
            if ref_seq is not None:
                raise ValueError(
                    "Reference sequence supplied for reference-free sequence frame"
                )
        elif (
            ref_seq is None or hashlib.sha256(ref_seq).digest() != parsed.ref_seq_digest
        ):
            raise ValueError("Missing or incorrect reference sequence")
        return parsed

    @classmethod
    def _inspect_frame(
        cls, frame: bytes, max_decoded_length: int | None
    ) -> DnaCompactSeqCodec._Frame:
        """Check frame structure and checksum without verifying its content.

        Raises:
            ValueError: If the limit, frame structure or checksum is invalid.
        """
        if max_decoded_length is not None and not cls._is_nonnegative_integer(
            max_decoded_length
        ):
            raise ValueError("Maximum decoded length must be a non-negative integer")
        if len(frame) < cls._HEADER.size + cls._CHECKSUM_SIZE:
            raise ValueError("Truncated sequence frame")

        magic, version, mode, decoded_length, payload_length, digest, ref_digest = (
            cls._HEADER.unpack_from(frame)
        )
        if (
            magic != cls.CODEC_ID.value.to_bytes(4, "big")
            or version != cls._VERSION
            or mode not in (cls._REF_FREE, cls._REF_BASED)
        ):
            raise ValueError("Unsupported sequence frame")
        if max_decoded_length is not None and decoded_length > max_decoded_length:
            raise ValueError("Decoded sequence exceeds the supplied maximum")
        if len(frame) != cls._HEADER.size + payload_length + cls._CHECKSUM_SIZE:
            raise ValueError("Invalid sequence frame length")
        if (
            hashlib.sha256(frame[: -cls._CHECKSUM_SIZE]).digest()
            != frame[-cls._CHECKSUM_SIZE :]
        ):
            raise ValueError("Sequence frame checksum mismatch")

        if mode == cls._REF_FREE and ref_digest != cls._ZERO_DIGEST:
            raise ValueError(
                "Invalid reference sequence digest in reference-free sequence frame"
            )
        return cls._Frame(
            decoded_length,
            digest,
            frame[cls._HEADER.size : -cls._CHECKSUM_SIZE],
            mode,
            ref_digest,
        )
