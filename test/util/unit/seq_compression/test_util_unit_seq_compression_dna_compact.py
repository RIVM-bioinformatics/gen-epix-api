import hashlib
import random

import pytest

from gen_epix.util import str_to_uuid
from gen_epix.util.seq_compression import DnaCompactSeqCompressor

EMPTY_FRAME = bytes.fromhex(
    "444e4143010000000000000000000000000000000000"
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "2e37a919676b3c3ca7775eb8d3f135c449dbb9b376e423ca2dd014af427c317c"
)


@pytest.mark.parametrize("reference", [None, "", "ACGTURYSWKMBDHVN"])
def test_public_codec_round_trip_preserves_order_and_iupac_symbols(reference):
    sequences = ["ACGTURYSWKMBDHVN", "", "uUtT", "AAAACCCCGGGTACCCGGGGTTTT"]
    frames = DnaCompactSeqCompressor.compress(sequences, reference)
    assert len(frames) == len(sequences)
    assert all(isinstance(frame, bytes) for frame in frames)
    assert DnaCompactSeqCompressor.decompress(
        frames,
        reference.lower() if reference is not None else None,
        max_decoded_length=24,
    ) == [sequence.lower() for sequence in sequences]


def test_public_codec_empty_list_and_empty_frame_golden_vector():
    assert DnaCompactSeqCompressor.compress([]) == []
    assert DnaCompactSeqCompressor.decompress([], max_decoded_length=0) == []
    prefix = (
        b"DNAC\x01\x00"
        + bytes(8)
        + (13).to_bytes(8, "big")
        + hashlib.sha256(b"").digest()
        + bytes(32)
        + bytes(8)
        + b"\x40"
        + bytes(4)
    )
    expected = prefix + hashlib.sha256(prefix).digest()
    assert DnaCompactSeqCompressor.compress([""]) == [expected]
    assert DnaCompactSeqCompressor.decompress([expected], max_decoded_length=0) == [""]


def test_public_codec_filters_only_target_gaps_when_explicitly_requested():
    frames = DnaCompactSeqCompressor.compress(["A-C-", "--"], filter_gaps=True)
    assert DnaCompactSeqCompressor.decompress(frames, max_decoded_length=2) == [
        "ac",
        "",
    ]
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.compress(["A-C"])
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.compress(["A-x"], filter_gaps=True)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.compress(["ac"], "A-C", filter_gaps=True)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.decompress([], "A-C", max_decoded_length=0)


@pytest.mark.parametrize("sequence", ["x", "a c", "a\nc", "\u212a", "\u00e4", "ac-"])
def test_public_codec_rejects_non_iupac_symbols(sequence):
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.compress([sequence])


@pytest.mark.parametrize("value", [None, "ac", ("ac",), 1])
def test_public_codec_rejects_non_list_inputs(value):
    with pytest.raises(TypeError, match="list"):
        DnaCompactSeqCompressor.compress(value)
    with pytest.raises(TypeError, match="list"):
        DnaCompactSeqCompressor.decompress(value, max_decoded_length=2)


@pytest.mark.parametrize("value", [None, 1, "true"])
def test_public_codec_rejects_non_boolean_gap_flags(value):
    with pytest.raises(TypeError, match="boolean"):
        DnaCompactSeqCompressor.compress([], filter_gaps=value)


def test_public_codec_rejects_invalid_sequence_and_reference_types():
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCompressor.compress([b"ac"])
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCompressor.compress([], b"ac")
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCompressor.decompress([], b"ac", max_decoded_length=0)
    with pytest.raises(TypeError, match="bytes"):
        DnaCompactSeqCompressor.decompress(["frame"], max_decoded_length=0)


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_public_codec_rejects_invalid_decoded_length_limit_for_empty_input(limit):
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor.decompress([], max_decoded_length=limit)


def test_public_codec_enforces_limit_per_contig():
    frames = DnaCompactSeqCompressor.compress(["ac", "gta"])
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCompressor.decompress(frames, max_decoded_length=2)
    assert DnaCompactSeqCompressor.decompress(frames, max_decoded_length=3) == [
        "ac",
        "gta",
    ]


def test_public_codec_allows_omitted_or_none_length_limit():
    frames = DnaCompactSeqCompressor.compress(["A-C"], None, True)
    assert DnaCompactSeqCompressor.decompress(frames) == ["ac"]
    assert DnaCompactSeqCompressor.decompress(frames, None, None) == ["ac"]
    assert DnaCompactSeqCompressor.decompress([], max_decoded_length=None) == []


@pytest.mark.parametrize("reference", [None, "TGCA"])
def test_public_codec_rejects_missing_or_wrong_reference(reference):
    frames = DnaCompactSeqCompressor.compress(["ACGT"], "ACGT")
    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCompressor.decompress(frames, reference, max_decoded_length=4)


@pytest.mark.parametrize("reference", ["", "ACGTURYSWKMBDHVN"])
def test_reference_digest_stores_uuid_of_normalized_reference(reference):
    frame = DnaCompactSeqCompressor.compress(["acgt"], reference)[0]
    reference_digest = DnaCompactSeqCompressor._HEADER.unpack_from(frame)[-1]

    assert reference_digest[:16] == str_to_uuid(reference.lower()).bytes
    assert DnaCompactSeqCompressor.decompress([frame], reference.lower()) == ["acgt"]


@pytest.mark.parametrize("reference", [None, "", "ACGTURYSWKMBDHVN"])
def test_inspect_frame_returns_declared_ids_without_reference(reference):
    frame = DnaCompactSeqCompressor.compress(["ACGTU"], reference)[0]
    info = DnaCompactSeqCompressor.inspect_frame(frame, 5)

    assert info.decoded_length == 5
    assert info.sequence_id == str_to_uuid("acgtu")
    assert info.reference_id == (
        None if reference is None else str_to_uuid(reference.lower())
    )


def test_inspect_frame_does_not_claim_to_validate_payload():
    frame = DnaCompactSeqCompressor._pack_frame(b"acgt", b"invalid", b"acgt")

    info = DnaCompactSeqCompressor.inspect_frame(frame)

    assert info.sequence_id == str_to_uuid("acgt")
    assert info.reference_id == str_to_uuid("acgt")
    with pytest.raises(ValueError):
        DnaCompactSeqCompressor._decode_payload(b"invalid", 4, b"acgt")


def test_inspect_frame_rejects_bad_type_limit_and_checksum():
    frame = DnaCompactSeqCompressor.compress(["acgt"])[0]
    with pytest.raises(TypeError, match="bytes"):
        DnaCompactSeqCompressor.inspect_frame(bytearray(frame))
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor.inspect_frame(frame, True)
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCompressor.inspect_frame(frame, 3)
    corrupted = bytearray(frame)
    corrupted[-1] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCompressor.inspect_frame(bytes(corrupted))


@pytest.mark.parametrize("digest_offset", [0, 16])
def test_public_codec_rejects_tampered_reference_identity(digest_offset):
    frame = bytearray(DnaCompactSeqCompressor.compress(["acgt"], "acgt")[0])
    reference_digest_offset = DnaCompactSeqCompressor._HEADER.size - 32
    frame[reference_digest_offset + digest_offset] ^= 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()

    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCompressor.decompress([bytes(frame)], "ACGT")


def test_public_codec_rejects_reference_for_reference_free_frames():
    frames = DnaCompactSeqCompressor.compress(["ac"])
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCompressor.decompress(frames, "", max_decoded_length=2)


def test_public_codec_rejects_corrupted_frame():
    frame = bytearray(DnaCompactSeqCompressor.compress(["ac"])[0])
    frame[-1] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCompressor.decompress([bytes(frame)], max_decoded_length=2)


def test_public_codec_rejects_wrong_decoded_length():
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Literal(b"a")]
    )
    frame = DnaCompactSeqCompressor._pack_frame(b"aa", payload, None)
    with pytest.raises(ValueError, match="length"):
        DnaCompactSeqCompressor.decompress([frame], max_decoded_length=2)


def test_public_codec_rejects_wrong_decoded_digest():
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Literal(b"a")]
    )
    frame = DnaCompactSeqCompressor._pack_frame(b"c", payload, None)
    with pytest.raises(ValueError, match="digest"):
        DnaCompactSeqCompressor.decompress([frame], max_decoded_length=1)


def test_public_codec_rejects_non_iupac_decoded_sequence():
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Literal(b"x")]
    )
    frame = DnaCompactSeqCompressor._pack_frame(b"x", payload, None)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCompressor.decompress([frame], max_decoded_length=1)


def make_raw_payload(count, records):
    encoder = DnaCompactSeqCompressor._Encoder()
    model = DnaCompactSeqCompressor._create_context_model()
    DnaCompactSeqCompressor._write_payload_bytes(encoder, model, records)
    return count.to_bytes(8, "big") + DnaCompactSeqCompressor._finish_coder(encoder)


@pytest.mark.parametrize(
    "sequence,reference",
    [
        (b"", None),
        (b"acgturyswkmbdhvn", None),
        (b"aaaaccccgggtacccggggtttt", None),
        (b"acgt" * 8 + b"nu", b"tttt" + b"acgt" * 8),
        (b"acgturyswkmbdhvn", b""),
    ],
)
def test_payload_round_trip_preserves_first_pass_output(sequence, reference):
    records = DnaCompactSeqCompressor._encode_matches(sequence, reference)
    payload = DnaCompactSeqCompressor._encode_payload(records)
    assert (
        DnaCompactSeqCompressor._decode_payload(payload, len(sequence), reference)
        == sequence
    )


def test_empty_payload_matches_format_golden_vector():
    payload = bytes(8) + b"\x40" + bytes(4)
    assert DnaCompactSeqCompressor._encode_payload([]) == payload
    assert DnaCompactSeqCompressor._decode_payload(payload, 0, None) == b""


@pytest.mark.parametrize("expected_length", [-1, True, 1.5, None])
def test_payload_rejects_invalid_expected_length(expected_length):
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor._decode_payload(b"", expected_length, None)


@pytest.mark.parametrize("payload", [b"", bytes(12), None, bytearray(13)])
def test_payload_rejects_invalid_or_short_input(payload):
    with pytest.raises(ValueError, match="Truncated or invalid"):
        DnaCompactSeqCompressor._decode_payload(payload, 0, None)


def test_payload_rejects_record_count_above_decoded_length():
    payload = (2).to_bytes(8, "big") + b"\x40" + bytes(4)
    with pytest.raises(ValueError, match="record count"):
        DnaCompactSeqCompressor._decode_payload(payload, 1, None)


@pytest.mark.parametrize("suffix", [b"", b"\x00", b"\x01"])
def test_payload_rejects_truncation_and_extra_coder_data(suffix):
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Literal(b"acgt")]
    )
    invalid = payload[:-1] if not suffix else payload + suffix
    with pytest.raises(ValueError):
        DnaCompactSeqCompressor._decode_payload(invalid, 4, None)


@pytest.mark.parametrize(
    "records,expected_length,error",
    [
        (b"\x03", 1, "record tag"),
        (b"\x00" + bytes(8), 1, "literal record length"),
        (b"\x00" + (2).to_bytes(8, "big"), 1, "literal record length"),
        (b"\x00" + (2**64 - 1).to_bytes(8, "big"), 1, "literal record length"),
    ],
)
def test_payload_rejects_malformed_record_fields(records, expected_length, error):
    payload = make_raw_payload(1, records)
    with pytest.raises(ValueError, match=error):
        DnaCompactSeqCompressor._decode_payload(payload, expected_length, None)


def test_payload_rejects_match_with_unavailable_source():
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Match(0, 12, False)]
    )
    with pytest.raises(ValueError, match="available source"):
        DnaCompactSeqCompressor._decode_payload(payload, 12, None)


def test_payload_rejects_incorrect_final_decoded_length():
    payload = DnaCompactSeqCompressor._encode_payload(
        [DnaCompactSeqCompressor._Literal(b"a")]
    )
    with pytest.raises(ValueError, match="length does not match"):
        DnaCompactSeqCompressor._decode_payload(payload, 2, None)


@pytest.mark.parametrize(
    "record",
    [
        DnaCompactSeqCompressor._Literal(b""),
        DnaCompactSeqCompressor._Literal("a"),
        DnaCompactSeqCompressor._Match(-1, 12, False),
        DnaCompactSeqCompressor._Match(2**64, 12, False),
        DnaCompactSeqCompressor._Match(0, 11, False),
        DnaCompactSeqCompressor._Match(0, 2**64, False),
        DnaCompactSeqCompressor._Match(0, 12, 1),
        object(),
    ],
)
def test_payload_encoder_rejects_invalid_records(record):
    with pytest.raises(ValueError, match="Invalid"):
        DnaCompactSeqCompressor._encode_payload([record])


@pytest.mark.parametrize("bit,expected", [(0, 2181), (1, 1983)])
def test_context_model_initial_and_second_predictions(bit, expected):
    model = DnaCompactSeqCompressor._create_context_model()
    prediction = DnaCompactSeqCompressor._predict_context(model)
    assert prediction.probability_zero == 2048
    DnaCompactSeqCompressor._update_context(model, prediction, bit)
    assert DnaCompactSeqCompressor._predict_context(model).probability_zero == expected


@pytest.mark.parametrize("bits,expected", [([0, 1], b"\x50"), ([1, 0], b"\x90")])
def test_context_model_arithmetic_golden_vectors(bits, expected):
    model = DnaCompactSeqCompressor._create_context_model()
    encoder = DnaCompactSeqCompressor._Encoder()
    for bit in bits:
        prediction = DnaCompactSeqCompressor._predict_context(model)
        DnaCompactSeqCompressor._encode_coder_bit(
            encoder, bit, prediction.probability_zero
        )
        DnaCompactSeqCompressor._update_context(model, prediction, bit)
    assert DnaCompactSeqCompressor._finish_coder(encoder) == expected + bytes(4)


def test_context_model_instances_have_independent_state():
    first = DnaCompactSeqCompressor._create_context_model()
    second = DnaCompactSeqCompressor._create_context_model()
    prediction = DnaCompactSeqCompressor._predict_context(first)
    DnaCompactSeqCompressor._update_context(first, prediction, 0)
    assert DnaCompactSeqCompressor._predict_context(second).probability_zero == 2048


def test_context_model_rescales_counts_and_caps_runs():
    model = DnaCompactSeqCompressor._create_context_model()
    for _ in range(1022):
        prediction = DnaCompactSeqCompressor._predict_context(model)
        DnaCompactSeqCompressor._update_context(model, prediction, 0)
    assert (model.zero_counts[0], model.one_counts[0]) == (512, 1)
    assert model.run_lengths[0] == 255
    prediction = DnaCompactSeqCompressor._predict_context(model)
    DnaCompactSeqCompressor._update_context(model, prediction, 1)
    assert (model.last_bits[0], model.run_lengths[0]) == (2, 1)


@pytest.mark.parametrize("bit", [-1, 2, True, 0.0, None])
def test_context_model_rejects_invalid_bits_without_changing_state(bit):
    model = DnaCompactSeqCompressor._create_context_model()
    prediction = DnaCompactSeqCompressor._predict_context(model)
    with pytest.raises(ValueError, match="integer bit"):
        DnaCompactSeqCompressor._update_context(model, prediction, bit)
    assert DnaCompactSeqCompressor._predict_context(model) == prediction


@pytest.mark.parametrize("numerator,expected", [(-5, -2), (-1, 0), (0, 0), (5, 2)])
def test_context_model_signed_division_rounds_toward_zero(numerator, expected):
    assert DnaCompactSeqCompressor._divide_toward_zero(numerator, 2) == expected


@pytest.mark.parametrize(
    "data", [b"", b"gattacanu", bytes(range(32)), bytes([255] * 24)]
)
def test_context_model_and_arithmetic_coder_round_trip(data):
    bits = [(byte >> shift) & 1 for byte in data for shift in range(7, -1, -1)]
    encoder = DnaCompactSeqCompressor._Encoder()
    encoder_model = DnaCompactSeqCompressor._create_context_model()
    probabilities = []
    for bit in bits:
        prediction = DnaCompactSeqCompressor._predict_context(encoder_model)
        probabilities.append(prediction.probability_zero)
        DnaCompactSeqCompressor._encode_coder_bit(
            encoder, bit, prediction.probability_zero
        )
        DnaCompactSeqCompressor._update_context(encoder_model, prediction, bit)

    decoder = DnaCompactSeqCompressor._start_coder(
        DnaCompactSeqCompressor._finish_coder(encoder)
    )
    decoder_model = DnaCompactSeqCompressor._create_context_model()
    decoded = []
    for probability in probabilities:
        prediction = DnaCompactSeqCompressor._predict_context(decoder_model)
        assert prediction.probability_zero == probability
        bit = DnaCompactSeqCompressor._decode_coder_bit(
            decoder, prediction.probability_zero
        )
        DnaCompactSeqCompressor._update_context(decoder_model, prediction, bit)
        decoded.append(bit)
    assert decoded == bits
    assert decoder_model.history == encoder_model.history


@pytest.mark.parametrize(
    "bits,probabilities,expected",
    [
        ([], [], b"\x40"),
        ([0], [2048], b"\x20"),
        ([1], [2048], b"\xa0"),
        ([0, 1, 0, 1], [2048] * 4, b"\x54"),
        ([0, 1], [1024, 3072], b"\x34"),
        ([0, 1], [3072, 2048], b"\x80"),
    ],
)
def test_arithmetic_coder_hand_calculated_vectors(bits, probabilities, expected):
    encoder = DnaCompactSeqCompressor._Encoder()
    for bit, probability in zip(bits, probabilities):
        DnaCompactSeqCompressor._encode_coder_bit(encoder, bit, probability)
    payload = DnaCompactSeqCompressor._finish_coder(encoder)
    assert payload == expected + bytes(4)

    decoder = DnaCompactSeqCompressor._start_coder(payload)
    assert [
        DnaCompactSeqCompressor._decode_coder_bit(decoder, probability)
        for probability in probabilities
    ] == bits


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_arithmetic_coder_round_trip_with_changing_probabilities(seed):
    generator = random.Random(seed)
    bits = [generator.randrange(2) for _ in range(1000)]
    probabilities = [
        generator.choice([1, 2, 1024, 2048, 3072, 4094, 4095]) for _ in bits
    ]
    encoder = DnaCompactSeqCompressor._Encoder()
    for bit, probability in zip(bits, probabilities):
        DnaCompactSeqCompressor._encode_coder_bit(encoder, bit, probability)
    decoder = DnaCompactSeqCompressor._start_coder(
        DnaCompactSeqCompressor._finish_coder(encoder)
    )
    assert [
        DnaCompactSeqCompressor._decode_coder_bit(decoder, probability)
        for probability in probabilities
    ] == bits


@pytest.mark.parametrize("probability", [0, 4096, -1, True, 1.5, None])
def test_arithmetic_coder_rejects_invalid_probabilities(probability):
    encoder = DnaCompactSeqCompressor._Encoder()
    decoder = DnaCompactSeqCompressor._start_coder(bytes(4))
    with pytest.raises(ValueError, match="Probability"):
        DnaCompactSeqCompressor._encode_coder_bit(encoder, 0, probability)
    with pytest.raises(ValueError, match="Probability"):
        DnaCompactSeqCompressor._decode_coder_bit(decoder, probability)


@pytest.mark.parametrize("bit", [-1, 2, True, 0.0, None])
def test_arithmetic_coder_rejects_invalid_bits(bit):
    with pytest.raises(ValueError, match="integer bit"):
        DnaCompactSeqCompressor._encode_coder_bit(
            DnaCompactSeqCompressor._Encoder(), bit, 2048
        )


def test_arithmetic_coder_rejects_use_after_finalization():
    encoder = DnaCompactSeqCompressor._Encoder()
    DnaCompactSeqCompressor._finish_coder(encoder)
    with pytest.raises(ValueError, match="already finalized"):
        DnaCompactSeqCompressor._finish_coder(encoder)
    with pytest.raises(ValueError, match="already finalized"):
        DnaCompactSeqCompressor._encode_coder_bit(encoder, 0, 2048)


@pytest.mark.parametrize("payload", [b"", b"\x00" * 3, None, bytearray(4)])
def test_arithmetic_decoder_rejects_invalid_or_short_payload(payload):
    with pytest.raises(ValueError, match="Truncated or invalid"):
        DnaCompactSeqCompressor._start_coder(payload)


def test_arithmetic_decoder_rejects_missing_lookahead_bits():
    decoder = DnaCompactSeqCompressor._start_coder(bytes(4))
    with pytest.raises(ValueError, match="Truncated"):
        DnaCompactSeqCompressor._decode_coder_bit(decoder, 2048)


@pytest.mark.parametrize("reference", [None, b"", b"acgt"])
def test_frame_round_trip_preserves_payload_and_sequence_identity(reference):
    frame = DnaCompactSeqCompressor._pack_frame(b"acgtnu", b"compressed", reference)

    decoded = DnaCompactSeqCompressor._unpack_frame(frame, 6, reference)

    assert decoded.decoded_length == 6
    assert decoded.decoded_digest == hashlib.sha256(b"acgtnu").digest()
    assert decoded.payload == b"compressed"


def test_empty_frame_matches_format_golden_vector():
    assert DnaCompactSeqCompressor._pack_frame(b"", b"", None) == EMPTY_FRAME
    assert DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, 0, None).payload == b""


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_invalid_length_limit_is_rejected(limit):
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, limit, None)


def test_frame_allows_no_decoded_length_limit():
    assert (
        DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, None, None).decoded_length
        == 0
    )


def test_decoded_length_limit_is_enforced():
    frame = DnaCompactSeqCompressor._pack_frame(b"ac", b"x", None)
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCompressor._unpack_frame(frame, 1, None)
    assert DnaCompactSeqCompressor._unpack_frame(frame, 2, None).decoded_length == 2


@pytest.mark.parametrize("frame", [b"", EMPTY_FRAME[:20], EMPTY_FRAME[:-1]])
def test_truncated_frame_is_rejected(frame):
    with pytest.raises(ValueError):
        DnaCompactSeqCompressor._unpack_frame(frame, 0, None)


@pytest.mark.parametrize("offset,value", [(0, 0), (4, 2), (5, 2)])
def test_unsupported_header_is_rejected(offset, value):
    frame = bytearray(EMPTY_FRAME)
    frame[offset] = value
    with pytest.raises(ValueError, match="Unsupported"):
        DnaCompactSeqCompressor._unpack_frame(bytes(frame), 0, None)


def test_extra_bytes_and_corrupt_payload_are_rejected():
    frame = DnaCompactSeqCompressor._pack_frame(b"a", b"x", None)
    with pytest.raises(ValueError, match="length"):
        DnaCompactSeqCompressor._unpack_frame(frame + b"x", 1, None)
    corrupted = bytearray(frame)
    corrupted[-33] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCompressor._unpack_frame(bytes(corrupted), 1, None)


@pytest.mark.parametrize("reference", [None, b"different"])
def test_missing_or_wrong_reference_is_rejected(reference):
    frame = DnaCompactSeqCompressor._pack_frame(b"a", b"x", b"reference")
    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCompressor._unpack_frame(frame, 1, reference)


def test_reference_is_rejected_for_reference_free_frame():
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCompressor._unpack_frame(EMPTY_FRAME, 0, b"")


def test_nonzero_reference_digest_in_reference_free_frame_is_rejected():
    frame = bytearray(EMPTY_FRAME)
    frame[54] = 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCompressor._unpack_frame(bytes(frame), 0, None)


@pytest.mark.parametrize(
    "sequence,reference",
    [
        (b"", None),
        (b"acgturyswkmbdhvn", None),
        (b"acgt" * 20 + b"nu", None),
        (b"acgtacgtacgtnacgtacgtacgt", b"ttttacgtacgtacgtgggg"),
        (b"acgturyswkmbdhvn", b""),
        (b"ttttacgtacgtacgtgggg", b"ttttacgtacgtacgtgggg"),
    ],
)
def test_first_pass_reconstructs_sequences(sequence, reference):
    records = DnaCompactSeqCompressor._encode_matches(sequence, reference)
    assert (
        DnaCompactSeqCompressor._decode_matches(records, len(sequence), reference)
        == sequence
    )


def test_first_pass_encodes_reverse_complement_match():
    first = b"aaaaccccgggt"
    sequence = first + b"acccggggtttt"
    records = DnaCompactSeqCompressor._encode_matches(sequence, None)
    assert records == [
        DnaCompactSeqCompressor._Literal(first),
        DnaCompactSeqCompressor._Match(0, 12, True),
    ]
    assert (
        DnaCompactSeqCompressor._decode_matches(records, len(sequence), None)
        == sequence
    )


def test_reverse_complement_preserves_iupac_ambiguities():
    first = b"ryswkmbdhvna"
    sequence = first + b"tnbdhvkmwsry"
    records = DnaCompactSeqCompressor._encode_matches(sequence, None)
    assert records == [
        DnaCompactSeqCompressor._Literal(first),
        DnaCompactSeqCompressor._Match(0, 12, True),
    ]
    assert (
        DnaCompactSeqCompressor._decode_matches(records, len(sequence), None)
        == sequence
    )


def test_first_pass_prefers_forward_for_an_equal_reverse_match():
    sequence = b"acgt" * 8
    assert DnaCompactSeqCompressor._find_match(sequence, 16, None) == (
        DnaCompactSeqCompressor._Match(0, 16, False)
    )


def test_first_pass_uses_nearest_equal_match():
    sequence = b"c" * 12 + b"g" * 12 + b"c" * 12 + b"a" * 12 + b"c" * 12
    assert DnaCompactSeqCompressor._find_match(sequence, 48, None) == (
        DnaCompactSeqCompressor._Match(24, 12, False)
    )


@pytest.mark.parametrize("distance,expected", [(4096, 0), (4097, None)])
def test_first_pass_respects_sliding_window(distance, expected):
    sequence = b"c" * 12 + b"u" * (distance - 12) + b"c" * 12
    match = DnaCompactSeqCompressor._find_match(sequence, distance, None)
    assert (match.position if match is not None else None) == expected


def test_first_pass_preserves_uracil_instead_of_reverse_complementing_it():
    sequence = b"u" * 12 + b"a" * 12
    records = DnaCompactSeqCompressor._encode_matches(sequence, None)
    assert records == [DnaCompactSeqCompressor._Literal(sequence)]
    assert (
        DnaCompactSeqCompressor._decode_matches(records, len(sequence), None)
        == sequence
    )


def test_reverse_match_extension_stops_before_uracil():
    sequence = b"u" + b"aaaaccccgggt" + b"acccggggtttt" + b"a"
    assert DnaCompactSeqCompressor._find_match(sequence, 13, None) == (
        DnaCompactSeqCompressor._Match(1, 12, True)
    )


@pytest.mark.parametrize("expected_length", [-1, True, 1.5, None])
def test_first_pass_rejects_invalid_expected_length(expected_length):
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCompressor._decode_matches([], expected_length, None)


@pytest.mark.parametrize(
    "records,expected_length,reference",
    [
        ([object()], 0, None),
        ([DnaCompactSeqCompressor._Literal(b"")], 0, None),
        ([DnaCompactSeqCompressor._Literal(b"ac")], 1, None),
        ([DnaCompactSeqCompressor._Match(-1, 12, False)], 12, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(0, 11, False)], 11, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(0, 12, 1)], 12, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(0, 12, False)], 11, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(1, 12, False)], 12, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(0, 12, True)], 12, b"a" * 12),
        ([DnaCompactSeqCompressor._Match(0, 12, False)], 12, None),
        ([DnaCompactSeqCompressor._Literal(b"a")], 2, None),
    ],
)
def test_first_pass_rejects_invalid_records(records, expected_length, reference):
    with pytest.raises(ValueError):
        DnaCompactSeqCompressor._decode_matches(records, expected_length, reference)


def test_first_pass_rejects_reverse_match_containing_uracil():
    records = [
        DnaCompactSeqCompressor._Literal(b"u" * 12),
        DnaCompactSeqCompressor._Match(0, 12, True),
    ]
    with pytest.raises(ValueError, match="uracil"):
        DnaCompactSeqCompressor._decode_matches(records, 24, None)


def test_first_pass_rejects_match_outside_sliding_window():
    records = [
        DnaCompactSeqCompressor._Literal(b"a" * 4097),
        DnaCompactSeqCompressor._Match(0, 12, False),
    ]
    with pytest.raises(ValueError, match="sliding window"):
        DnaCompactSeqCompressor._decode_matches(records, 4109, None)
