"""Test DNA-COMPACT frames, records and codec behavior."""

# Tests inspect private details to verify the binary frame contract.
# Exact empty-list returns matter.
# pylint: disable=protected-access,use-implicit-booleaness-not-comparison

import hashlib
import random

import pytest

from gen_epix.biocodec import DnaCompactSeqCodec
from gen_epix.util import str_to_uuid

EMPTY_FRAME = bytes.fromhex(
    "aa63bf3e010000000000000000000000000000000000"
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    "0000000000000000000000000000000000000000000000000000000000000000"
    "f93e7bcf3614b9a81cf9b69ac7e9bc5815c8905cc76bd52c1c48b7aeffa96bfa"
)


@pytest.mark.parametrize("reference", [None, "", "ACGTURYSWKMBDHVN"])
def test_public_codec_round_trip_preserves_order_and_iupac_symbols(reference):
    """Test public codec round trip preserves order and IUPAC symbols."""
    sequences = ["ACGTURYSWKMBDHVN", "", "uUtT", "AAAACCCCGGGTACCCGGGGTTTT"]
    frames = DnaCompactSeqCodec.encode_many(sequences, reference)
    assert len(frames) == len(sequences)
    assert all(isinstance(frame, bytes) for frame in frames)
    assert DnaCompactSeqCodec.decode_many(
        frames,
        reference.lower() if reference is not None else None,
        max_decoded_length=24,
    ) == [sequence.lower() for sequence in sequences]


def test_public_codec_empty_list_and_empty_frame_golden_vector():
    """Test public codec empty list and empty frame golden vector."""
    assert DnaCompactSeqCodec.encode_many([]) == []
    assert DnaCompactSeqCodec.decode_many([], max_decoded_length=0) == []
    prefix = (
        DnaCompactSeqCodec.CODEC_ID.value.to_bytes(4, "big")
        + b"\x01\x00"
        + bytes(8)
        + (13).to_bytes(8, "big")
        + hashlib.sha256(b"").digest()
        + bytes(32)
        + bytes(8)
        + b"\x40"
        + bytes(4)
    )
    expected = prefix + hashlib.sha256(prefix).digest()
    assert DnaCompactSeqCodec.encode_many([""]) == [expected]
    assert DnaCompactSeqCodec.decode_many([expected], max_decoded_length=0) == [""]


def test_public_codec_filters_only_target_gaps_when_explicitly_requested():
    """Test public codec filters only target gaps when explicitly requested."""
    frames = DnaCompactSeqCodec.encode_many(["A-C-", "--"], filter_gaps=True)
    assert DnaCompactSeqCodec.decode_many(frames, max_decoded_length=2) == [
        "ac",
        "",
    ]
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.encode_many(["A-C"])
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.encode_many(["A-x"], filter_gaps=True)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.encode_many(["ac"], "A-C", filter_gaps=True)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.decode_many([], "A-C", max_decoded_length=0)


@pytest.mark.parametrize("sequence", ["x", "a c", "a\nc", "\u212a", "\u00e4", "ac-"])
def test_public_codec_rejects_non_iupac_symbols(sequence):
    """Test public codec rejects non IUPAC symbols."""
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.encode_many([sequence])


@pytest.mark.parametrize("value", [None, "ac", 1])
def test_public_codec_rejects_non_iterable_or_single_string_inputs(value):
    """Test public codec rejects non iterable or single string inputs."""
    with pytest.raises(TypeError):
        DnaCompactSeqCodec.encode_many(value)
    with pytest.raises(TypeError):
        DnaCompactSeqCodec.decode_many(value, max_decoded_length=2)


@pytest.mark.parametrize("value", [None, 1, "true"])
def test_public_codec_rejects_non_boolean_gap_flags(value):
    """Test public codec rejects non boolean gap flags."""
    with pytest.raises(TypeError, match="boolean"):
        DnaCompactSeqCodec.encode_many([], filter_gaps=value)


def test_public_codec_rejects_invalid_sequence_and_reference_types():
    """Test public codec rejects invalid sequence and reference types."""
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCodec.encode_many([b"ac"])
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCodec.encode_many([], b"ac")
    with pytest.raises(TypeError, match="strings"):
        DnaCompactSeqCodec.decode_many([], b"ac", max_decoded_length=0)
    with pytest.raises(TypeError, match="bytes"):
        DnaCompactSeqCodec.decode_many(["frame"], max_decoded_length=0)


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_public_codec_rejects_invalid_decoded_length_limit_for_empty_input(limit):
    """Test public codec rejects invalid decoded length limit for empty input."""
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCodec.decode_many([], max_decoded_length=limit)


def test_public_codec_enforces_limit_per_contig():
    """Test public codec enforces limit per contig."""
    frames = DnaCompactSeqCodec.encode_many(["ac", "gta"])
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCodec.decode_many(frames, max_decoded_length=2)
    assert DnaCompactSeqCodec.decode_many(frames, max_decoded_length=3) == [
        "ac",
        "gta",
    ]


def test_public_codec_allows_omitted_or_none_length_limit():
    """Test public codec allows omitted or none length limit."""
    frames = DnaCompactSeqCodec.encode_many(["A-C"], None, True)
    assert DnaCompactSeqCodec.decode_many(frames) == ["ac"]
    assert DnaCompactSeqCodec.decode_many(frames, None, None) == ["ac"]
    assert DnaCompactSeqCodec.decode_many([], max_decoded_length=None) == []


@pytest.mark.parametrize("reference", [None, "TGCA"])
def test_public_codec_rejects_missing_or_wrong_reference(reference):
    """Test public codec rejects missing or wrong reference."""
    frames = DnaCompactSeqCodec.encode_many(["ACGT"], "ACGT")
    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCodec.decode_many(frames, reference, max_decoded_length=4)


@pytest.mark.parametrize("reference", ["", "ACGTURYSWKMBDHVN"])
def test_reference_digest_stores_uuid_of_normalized_reference(reference):
    """Test reference digest stores UUID of normalized reference."""
    frame = DnaCompactSeqCodec.encode_many(["acgt"], reference)[0]
    reference_digest = DnaCompactSeqCodec._HEADER.unpack_from(frame)[-1]

    assert reference_digest[:16] == str_to_uuid(reference.lower()).bytes
    assert DnaCompactSeqCodec.decode_many([frame], reference.lower()) == ["acgt"]


@pytest.mark.parametrize("reference", [None, "", "ACGTURYSWKMBDHVN"])
def test_get_seq_info_returns_declared_ids_without_reference(reference):
    """Test get seq info returns declared ids without reference."""
    frame = DnaCompactSeqCodec.encode_many(["ACGTU"], reference)[0]
    info = DnaCompactSeqCodec.get_seq_info(frame)

    assert info.length == 5
    assert info.seq_id == str_to_uuid("acgtu")
    assert info.ref_seq_id == (
        None if reference is None else str_to_uuid(reference.lower())
    )
    assert DnaCompactSeqCodec.get_ref_seq_id(frame) == info.ref_seq_id


def test_get_seq_info_does_not_claim_to_validate_payload():
    """Test get seq info does not claim to validate payload."""
    frame = DnaCompactSeqCodec._pack_frame(b"acgt", b"invalid", b"acgt")

    info = DnaCompactSeqCodec.get_seq_info(frame)

    assert info.seq_id == str_to_uuid("acgt")
    assert info.ref_seq_id == str_to_uuid("acgt")
    with pytest.raises(ValueError):
        DnaCompactSeqCodec._decode_payload(b"invalid", 4, b"acgt")


def test_get_seq_info_rejects_bad_type_and_checksum():
    """Test get seq info rejects bad type and checksum."""
    frame = DnaCompactSeqCodec.encode_many(["acgt"])[0]
    with pytest.raises(TypeError, match="bytes"):
        DnaCompactSeqCodec.get_seq_info(bytearray(frame))
    corrupted = bytearray(frame)
    corrupted[-1] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCodec.get_seq_info(bytes(corrupted))


@pytest.mark.parametrize("digest_offset", [0, 16])
def test_public_codec_rejects_tampered_reference_identity(digest_offset):
    """Test public codec rejects tampered reference identity."""
    frame = bytearray(DnaCompactSeqCodec.encode_many(["acgt"], "acgt")[0])
    reference_digest_offset = DnaCompactSeqCodec._HEADER.size - 32
    frame[reference_digest_offset + digest_offset] ^= 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()

    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCodec.decode_many([bytes(frame)], "ACGT")


def test_public_codec_rejects_reference_for_reference_free_frames():
    """Test public codec rejects reference for reference free frames."""
    frames = DnaCompactSeqCodec.encode_many(["ac"])
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCodec.decode_many(frames, "", max_decoded_length=2)


def test_public_codec_rejects_corrupted_frame():
    """Test public codec rejects corrupted frame."""
    frame = bytearray(DnaCompactSeqCodec.encode_many(["ac"])[0])
    frame[-1] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCodec.decode_many([bytes(frame)], max_decoded_length=2)


def test_public_codec_rejects_wrong_decoded_length():
    """Test public codec rejects wrong decoded length."""
    payload = DnaCompactSeqCodec._encode_payload([DnaCompactSeqCodec._Literal(b"a")])
    frame = DnaCompactSeqCodec._pack_frame(b"aa", payload, None)
    with pytest.raises(ValueError, match="length"):
        DnaCompactSeqCodec.decode_many([frame], max_decoded_length=2)


def test_public_codec_rejects_wrong_decoded_digest():
    """Test public codec rejects wrong decoded digest."""
    payload = DnaCompactSeqCodec._encode_payload([DnaCompactSeqCodec._Literal(b"a")])
    frame = DnaCompactSeqCodec._pack_frame(b"c", payload, None)
    with pytest.raises(ValueError, match="digest"):
        DnaCompactSeqCodec.decode_many([frame], max_decoded_length=1)


def test_public_codec_rejects_non_iupac_decoded_sequence():
    """Test public codec rejects non IUPAC decoded sequence."""
    payload = DnaCompactSeqCodec._encode_payload([DnaCompactSeqCodec._Literal(b"x")])
    frame = DnaCompactSeqCodec._pack_frame(b"x", payload, None)
    with pytest.raises(ValueError, match="IUPAC"):
        DnaCompactSeqCodec.decode_many([frame], max_decoded_length=1)


def make_raw_payload(count, records):
    """Create a raw payload for frame-validation tests."""
    encoder = DnaCompactSeqCodec._Encoder()
    model = DnaCompactSeqCodec._create_context_model()
    DnaCompactSeqCodec._write_payload_bytes(encoder, model, records)
    return count.to_bytes(8, "big") + DnaCompactSeqCodec._finish_coder(encoder)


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
    """Test payload round trip preserves first pass output."""
    records = DnaCompactSeqCodec._encode_matches(sequence, reference)
    payload = DnaCompactSeqCodec._encode_payload(records)
    assert (
        DnaCompactSeqCodec._decode_payload(payload, len(sequence), reference)
        == sequence
    )


def test_empty_payload_matches_format_golden_vector():
    """Test empty payload matches format golden vector."""
    payload = bytes(8) + b"\x40" + bytes(4)
    assert DnaCompactSeqCodec._encode_payload([]) == payload
    assert DnaCompactSeqCodec._decode_payload(payload, 0, None) == b""


@pytest.mark.parametrize("expected_length", [-1, True, 1.5, None])
def test_payload_rejects_invalid_expected_length(expected_length):
    """Test payload rejects invalid expected length."""
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCodec._decode_payload(b"", expected_length, None)


@pytest.mark.parametrize("payload", [b"", bytes(12), None, bytearray(13)])
def test_payload_rejects_invalid_or_short_input(payload):
    """Test payload rejects invalid or short input."""
    with pytest.raises(ValueError, match="Truncated or invalid"):
        DnaCompactSeqCodec._decode_payload(payload, 0, None)


def test_payload_rejects_record_count_above_decoded_length():
    """Test payload rejects record count above decoded length."""
    payload = (2).to_bytes(8, "big") + b"\x40" + bytes(4)
    with pytest.raises(ValueError, match="record count"):
        DnaCompactSeqCodec._decode_payload(payload, 1, None)


@pytest.mark.parametrize("suffix", [b"", b"\x00", b"\x01"])
def test_payload_rejects_truncation_and_extra_coder_data(suffix):
    """Test payload rejects truncation and extra coder data."""
    payload = DnaCompactSeqCodec._encode_payload([DnaCompactSeqCodec._Literal(b"acgt")])
    invalid = payload[:-1] if not suffix else payload + suffix
    with pytest.raises(ValueError):
        DnaCompactSeqCodec._decode_payload(invalid, 4, None)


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
    """Test payload rejects malformed record fields."""
    payload = make_raw_payload(1, records)
    with pytest.raises(ValueError, match=error):
        DnaCompactSeqCodec._decode_payload(payload, expected_length, None)


def test_payload_rejects_match_with_unavailable_source():
    """Test payload rejects match with unavailable source."""
    payload = DnaCompactSeqCodec._encode_payload(
        [DnaCompactSeqCodec._Match(0, 12, False)]
    )
    with pytest.raises(ValueError, match="available source"):
        DnaCompactSeqCodec._decode_payload(payload, 12, None)


def test_payload_rejects_incorrect_final_decoded_length():
    """Test payload rejects incorrect final decoded length."""
    payload = DnaCompactSeqCodec._encode_payload([DnaCompactSeqCodec._Literal(b"a")])
    with pytest.raises(ValueError, match="length does not match"):
        DnaCompactSeqCodec._decode_payload(payload, 2, None)


@pytest.mark.parametrize(
    "record",
    [
        DnaCompactSeqCodec._Literal(b""),
        DnaCompactSeqCodec._Literal("a"),
        DnaCompactSeqCodec._Match(-1, 12, False),
        DnaCompactSeqCodec._Match(2**64, 12, False),
        DnaCompactSeqCodec._Match(0, 11, False),
        DnaCompactSeqCodec._Match(0, 2**64, False),
        DnaCompactSeqCodec._Match(0, 12, 1),
        object(),
    ],
)
def test_payload_encoder_rejects_invalid_records(record):
    """Test payload encoder rejects invalid records."""
    with pytest.raises(ValueError, match="Invalid"):
        DnaCompactSeqCodec._encode_payload([record])


@pytest.mark.parametrize(
    "history",
    [0, 1, 1 << 127, (1 << 128) - 1, 0x123456789ABCDEF123456789ABCDEF],
)
def test_context_slot_folds_all_history_chunks(history: int) -> None:
    """Compare context slots with independently folded history chunks."""
    slots = DnaCompactSeqCodec._get_context_slots(history)
    for index, mask in enumerate(DnaCompactSeqCodec._CONTEXT_MASKS):
        context = history & mask
        expected = 0
        while context:
            expected ^= context % 4096
            context //= 4096
        assert slots[index] == index * 4096 + expected


@pytest.mark.parametrize("bit", [0, 1])
def test_context_run_features_at_saturation(bit: int) -> None:
    """Check both run directions and count rescaling against exact probabilities."""
    model = DnaCompactSeqCodec._create_context_model()
    for length in range(1, 1024):
        prediction = DnaCompactSeqCodec._predict_context(model)
        DnaCompactSeqCodec._update_context(model, prediction, bit)
        model.history = 0
        if length in (1, 254, 255, 256, 1022, 1023):
            run = min(length, 255)
            zeros = run + 1 if bit == 0 else 1
            features = DnaCompactSeqCodec._predict_context(model).features
            assert features[0] == 4096 * zeros // (run + 2) - 2048
            count = length + 1 if length < 1022 else length - 510
            zeros = count if bit == 0 else 1
            assert features[1] == 4096 * zeros // (count + 1) - 2048


@pytest.mark.parametrize("bit,expected", [(0, 2181), (1, 1983)])
def test_context_model_initial_and_second_predictions(bit, expected):
    """Test context model initial and second predictions."""
    model = DnaCompactSeqCodec._create_context_model()
    prediction = DnaCompactSeqCodec._predict_context(model)
    assert prediction.probability_zero == 2048
    DnaCompactSeqCodec._update_context(model, prediction, bit)
    assert DnaCompactSeqCodec._predict_context(model).probability_zero == expected


@pytest.mark.parametrize(
    "estimate,expected",
    [(-1, -2047), (0, -2047), (1, -2047), (4095, 2047), (4096, 2047)],
)
def test_context_prediction_clamps_feature_bounds(estimate: int, expected: int) -> None:
    """Clamp prediction features at both supported bounds."""
    model = DnaCompactSeqCodec._create_context_model()
    model.estimates[0] = estimate
    prediction = DnaCompactSeqCodec._predict_context(model)
    assert prediction.features[2] == expected


@pytest.mark.parametrize(
    "weight,feature,expected",
    [(32768, 524288, 32768), (-32768, -524288, -32768), (0, 524288, 4095)],
)
def test_context_update_clamps_weight_bounds(
    weight: int, feature: int, expected: int
) -> None:
    """Clamp updated weights at both supported bounds."""
    model = DnaCompactSeqCodec._create_context_model()
    model.weights[0] = weight
    prediction = DnaCompactSeqCodec._ContextPrediction(1, [], [feature])
    DnaCompactSeqCodec._update_context(model, prediction, 0)
    assert model.weights[0] == expected


@pytest.mark.parametrize(
    "feature,expected",
    [(255, 0), (256, 1), (257, 1), (-255, 0), (-256, -1), (-257, -1)],
)
def test_context_update_rounds_weight_adjustments_toward_zero(
    feature: int, expected: int
) -> None:
    """Round positive and negative weight adjustments toward zero."""
    model = DnaCompactSeqCodec._create_context_model()
    model.weights[0] = 0
    prediction = DnaCompactSeqCodec._ContextPrediction(2048, [], [feature])
    DnaCompactSeqCodec._update_context(model, prediction, 0)
    assert model.weights[0] == expected


@pytest.mark.parametrize("bits,expected", [([0, 1], b"\x50"), ([1, 0], b"\x90")])
def test_context_model_arithmetic_golden_vectors(bits, expected):
    """Test context model arithmetic golden vectors."""
    model = DnaCompactSeqCodec._create_context_model()
    encoder = DnaCompactSeqCodec._Encoder()
    for bit in bits:
        prediction = DnaCompactSeqCodec._predict_context(model)
        DnaCompactSeqCodec._encode_coder_bit(encoder, bit, prediction.probability_zero)
        DnaCompactSeqCodec._update_context(model, prediction, bit)
    assert DnaCompactSeqCodec._finish_coder(encoder) == expected + bytes(4)


def test_context_model_instances_have_independent_state():
    """Test context model instances have independent state."""
    first = DnaCompactSeqCodec._create_context_model()
    second = DnaCompactSeqCodec._create_context_model()
    prediction = DnaCompactSeqCodec._predict_context(first)
    DnaCompactSeqCodec._update_context(first, prediction, 0)
    assert DnaCompactSeqCodec._predict_context(second).probability_zero == 2048


def test_context_model_rescales_counts_and_caps_runs():
    """Test context model rescales counts and caps runs."""
    model = DnaCompactSeqCodec._create_context_model()
    for _ in range(1022):
        prediction = DnaCompactSeqCodec._predict_context(model)
        DnaCompactSeqCodec._update_context(model, prediction, 0)
    assert (model.zero_counts[0], model.one_counts[0]) == (512, 1)
    assert model.run_lengths[0] == 255
    prediction = DnaCompactSeqCodec._predict_context(model)
    DnaCompactSeqCodec._update_context(model, prediction, 1)
    assert (model.last_bits[0], model.run_lengths[0]) == (2, 1)


@pytest.mark.parametrize("bit", [-1, 2, True, 0.0, None])
def test_context_model_rejects_invalid_bits_without_changing_state(bit):
    """Test context model rejects invalid bits without changing state."""
    model = DnaCompactSeqCodec._create_context_model()
    prediction = DnaCompactSeqCodec._predict_context(model)
    with pytest.raises(ValueError, match="integer bit"):
        DnaCompactSeqCodec._update_context(model, prediction, bit)
    assert DnaCompactSeqCodec._predict_context(model) == prediction


@pytest.mark.parametrize("numerator,expected", [(-5, -2), (-1, 0), (0, 0), (5, 2)])
def test_context_model_signed_division_rounds_toward_zero(numerator, expected):
    """Test context model signed division rounds toward zero."""
    assert DnaCompactSeqCodec._divide_toward_zero(numerator, 2) == expected


@pytest.mark.parametrize(
    "data", [b"", b"gattacanu", bytes(range(32)), bytes([255] * 24)]
)
def test_context_model_and_arithmetic_coder_round_trip(data):
    """Test context model and arithmetic coder round trip."""
    bits = [(byte >> shift) & 1 for byte in data for shift in range(7, -1, -1)]
    encoder = DnaCompactSeqCodec._Encoder()
    encoder_model = DnaCompactSeqCodec._create_context_model()
    probabilities = []
    for bit in bits:
        prediction = DnaCompactSeqCodec._predict_context(encoder_model)
        probabilities.append(prediction.probability_zero)
        DnaCompactSeqCodec._encode_coder_bit(encoder, bit, prediction.probability_zero)
        DnaCompactSeqCodec._update_context(encoder_model, prediction, bit)

    decoder = DnaCompactSeqCodec._start_coder(DnaCompactSeqCodec._finish_coder(encoder))
    decoder_model = DnaCompactSeqCodec._create_context_model()
    decoded = []
    for probability in probabilities:
        prediction = DnaCompactSeqCodec._predict_context(decoder_model)
        assert prediction.probability_zero == probability
        bit = DnaCompactSeqCodec._decode_coder_bit(decoder, prediction.probability_zero)
        DnaCompactSeqCodec._update_context(decoder_model, prediction, bit)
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
    """Test arithmetic coder hand calculated vectors."""
    encoder = DnaCompactSeqCodec._Encoder()
    for bit, probability in zip(bits, probabilities):
        DnaCompactSeqCodec._encode_coder_bit(encoder, bit, probability)
    payload = DnaCompactSeqCodec._finish_coder(encoder)
    assert payload == expected + bytes(4)

    decoder = DnaCompactSeqCodec._start_coder(payload)
    assert [
        DnaCompactSeqCodec._decode_coder_bit(decoder, probability)
        for probability in probabilities
    ] == bits


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_arithmetic_coder_round_trip_with_changing_probabilities(seed):
    """Test arithmetic coder round trip with changing probabilities."""
    generator = random.Random(seed)
    bits = [generator.randrange(2) for _ in range(1000)]
    probabilities = [
        generator.choice([1, 2, 1024, 2048, 3072, 4094, 4095]) for _ in bits
    ]
    encoder = DnaCompactSeqCodec._Encoder()
    for bit, probability in zip(bits, probabilities):
        DnaCompactSeqCodec._encode_coder_bit(encoder, bit, probability)
    decoder = DnaCompactSeqCodec._start_coder(DnaCompactSeqCodec._finish_coder(encoder))
    assert [
        DnaCompactSeqCodec._decode_coder_bit(decoder, probability)
        for probability in probabilities
    ] == bits


@pytest.mark.parametrize("probability", [0, 4096, -1, True, 1.5, None])
def test_arithmetic_coder_rejects_invalid_probabilities(probability):
    """Test arithmetic coder rejects invalid probabilities."""
    encoder = DnaCompactSeqCodec._Encoder()
    decoder = DnaCompactSeqCodec._start_coder(bytes(4))
    with pytest.raises(ValueError, match="Probability"):
        DnaCompactSeqCodec._encode_coder_bit(encoder, 0, probability)
    with pytest.raises(ValueError, match="Probability"):
        DnaCompactSeqCodec._decode_coder_bit(decoder, probability)


@pytest.mark.parametrize("bit", [-1, 2, True, 0.0, None])
def test_arithmetic_coder_rejects_invalid_bits(bit):
    """Test arithmetic coder rejects invalid bits."""
    with pytest.raises(ValueError, match="integer bit"):
        DnaCompactSeqCodec._encode_coder_bit(DnaCompactSeqCodec._Encoder(), bit, 2048)


def test_arithmetic_coder_rejects_use_after_finalization():
    """Test arithmetic coder rejects use after finalization."""
    encoder = DnaCompactSeqCodec._Encoder()
    DnaCompactSeqCodec._finish_coder(encoder)
    with pytest.raises(ValueError, match="already finalized"):
        DnaCompactSeqCodec._finish_coder(encoder)
    with pytest.raises(ValueError, match="already finalized"):
        DnaCompactSeqCodec._encode_coder_bit(encoder, 0, 2048)


@pytest.mark.parametrize("payload", [b"", b"\x00" * 3, None, bytearray(4)])
def test_arithmetic_decoder_rejects_invalid_or_short_payload(payload):
    """Test arithmetic decoder rejects invalid or short payload."""
    with pytest.raises(ValueError, match="Truncated or invalid"):
        DnaCompactSeqCodec._start_coder(payload)


def test_arithmetic_decoder_rejects_missing_lookahead_bits():
    """Test arithmetic decoder rejects missing lookahead bits."""
    decoder = DnaCompactSeqCodec._start_coder(bytes(4))
    with pytest.raises(ValueError, match="Truncated"):
        DnaCompactSeqCodec._decode_coder_bit(decoder, 2048)


@pytest.mark.parametrize("reference", [None, b"", b"acgt"])
def test_frame_round_trip_preserves_payload_and_sequence_identity(reference):
    """Test frame round trip preserves payload and sequence identity."""
    frame = DnaCompactSeqCodec._pack_frame(b"acgtnu", b"compressed", reference)

    decoded = DnaCompactSeqCodec._unpack_frame(frame, 6, reference)

    assert decoded.decoded_length == 6
    assert decoded.decoded_digest == hashlib.sha256(b"acgtnu").digest()
    assert decoded.payload == b"compressed"


def test_empty_frame_matches_format_golden_vector():
    """Test empty frame matches format golden vector."""
    assert DnaCompactSeqCodec._pack_frame(b"", b"", None) == EMPTY_FRAME
    assert DnaCompactSeqCodec._unpack_frame(EMPTY_FRAME, 0, None).payload == b""


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_invalid_length_limit_is_rejected(limit):
    """Test invalid length limit is rejected."""
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCodec._unpack_frame(EMPTY_FRAME, limit, None)


def test_frame_allows_no_decoded_length_limit():
    """Test frame allows no decoded length limit."""
    assert DnaCompactSeqCodec._unpack_frame(EMPTY_FRAME, None, None).decoded_length == 0


def test_decoded_length_limit_is_enforced():
    """Test decoded length limit is enforced."""
    frame = DnaCompactSeqCodec._pack_frame(b"ac", b"x", None)
    with pytest.raises(ValueError, match="exceeds"):
        DnaCompactSeqCodec._unpack_frame(frame, 1, None)
    assert DnaCompactSeqCodec._unpack_frame(frame, 2, None).decoded_length == 2


@pytest.mark.parametrize("frame", [b"", EMPTY_FRAME[:20], EMPTY_FRAME[:-1]])
def test_truncated_frame_is_rejected(frame):
    """Test truncated frame is rejected."""
    with pytest.raises(ValueError):
        DnaCompactSeqCodec._unpack_frame(frame, 0, None)


@pytest.mark.parametrize("offset,value", [(0, 0), (4, 2), (5, 2)])
def test_unsupported_header_is_rejected(offset, value):
    """Test unsupported header is rejected."""
    frame = bytearray(EMPTY_FRAME)
    frame[offset] = value
    with pytest.raises(ValueError, match="Unsupported"):
        DnaCompactSeqCodec._unpack_frame(bytes(frame), 0, None)


def test_extra_bytes_and_corrupt_payload_are_rejected():
    """Test extra bytes and corrupt payload are rejected."""
    frame = DnaCompactSeqCodec._pack_frame(b"a", b"x", None)
    with pytest.raises(ValueError, match="length"):
        DnaCompactSeqCodec._unpack_frame(frame + b"x", 1, None)
    corrupted = bytearray(frame)
    corrupted[-33] ^= 1
    with pytest.raises(ValueError, match="checksum"):
        DnaCompactSeqCodec._unpack_frame(bytes(corrupted), 1, None)


@pytest.mark.parametrize("reference", [None, b"different"])
def test_missing_or_wrong_reference_is_rejected(reference):
    """Test missing or wrong reference is rejected."""
    frame = DnaCompactSeqCodec._pack_frame(b"a", b"x", b"reference")
    with pytest.raises(ValueError, match="reference"):
        DnaCompactSeqCodec._unpack_frame(frame, 1, reference)


def test_reference_is_rejected_for_reference_free_frame():
    """Test reference is rejected for reference free frame."""
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCodec._unpack_frame(EMPTY_FRAME, 0, b"")


def test_nonzero_reference_digest_in_reference_free_frame_is_rejected():
    """Test nonzero reference digest in reference free frame is rejected."""
    frame = bytearray(EMPTY_FRAME)
    frame[54] = 1
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()
    with pytest.raises(ValueError, match="reference-free"):
        DnaCompactSeqCodec._unpack_frame(bytes(frame), 0, None)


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
    """Test first pass reconstructs sequences."""
    records = DnaCompactSeqCodec._encode_matches(sequence, reference)
    assert (
        DnaCompactSeqCodec._decode_matches(records, len(sequence), reference)
        == sequence
    )


def test_first_pass_encodes_reverse_complement_match():
    """Test first pass encodes reverse complement match."""
    first = b"aaaaccccgggt"
    sequence = first + b"acccggggtttt"
    records = DnaCompactSeqCodec._encode_matches(sequence, None)
    assert records == [
        DnaCompactSeqCodec._Literal(first),
        DnaCompactSeqCodec._Match(0, 12, True),
    ]
    assert DnaCompactSeqCodec._decode_matches(records, len(sequence), None) == sequence


def test_reverse_complement_preserves_iupac_ambiguities():
    """Test reverse complement preserves IUPAC ambiguities."""
    first = b"ryswkmbdhvna"
    sequence = first + b"tnbdhvkmwsry"
    records = DnaCompactSeqCodec._encode_matches(sequence, None)
    assert records == [
        DnaCompactSeqCodec._Literal(first),
        DnaCompactSeqCodec._Match(0, 12, True),
    ]
    assert DnaCompactSeqCodec._decode_matches(records, len(sequence), None) == sequence


def test_first_pass_prefers_forward_for_an_equal_reverse_match():
    """Test first pass prefers forward for an equal reverse match."""
    sequence = b"acgt" * 8
    assert DnaCompactSeqCodec._find_match(sequence, 16, None) == (
        DnaCompactSeqCodec._Match(0, 16, False)
    )


def test_first_pass_uses_nearest_equal_match():
    """Test first pass uses nearest equal match."""
    sequence = b"c" * 12 + b"g" * 12 + b"c" * 12 + b"a" * 12 + b"c" * 12
    assert DnaCompactSeqCodec._find_match(sequence, 48, None) == (
        DnaCompactSeqCodec._Match(24, 12, False)
    )


@pytest.mark.parametrize("distance,expected", [(4096, 0), (4097, None)])
def test_first_pass_respects_sliding_window(distance, expected):
    """Test first pass respects sliding window."""
    sequence = b"c" * 12 + b"u" * (distance - 12) + b"c" * 12
    match = DnaCompactSeqCodec._find_match(sequence, distance, None)
    assert (match.position if match is not None else None) == expected


def test_first_pass_preserves_uracil_instead_of_reverse_complementing_it():
    """Test first pass preserves uracil instead of reverse complementing it."""
    sequence = b"u" * 12 + b"a" * 12
    records = DnaCompactSeqCodec._encode_matches(sequence, None)
    assert records == [DnaCompactSeqCodec._Literal(sequence)]
    assert DnaCompactSeqCodec._decode_matches(records, len(sequence), None) == sequence


def test_reverse_match_extension_stops_before_uracil():
    """Test reverse match extension stops before uracil."""
    sequence = b"u" + b"aaaaccccgggt" + b"acccggggtttt" + b"a"
    assert DnaCompactSeqCodec._find_match(sequence, 13, None) == (
        DnaCompactSeqCodec._Match(1, 12, True)
    )


@pytest.mark.parametrize("expected_length", [-1, True, 1.5, None])
def test_first_pass_rejects_invalid_expected_length(expected_length):
    """Test first pass rejects invalid expected length."""
    with pytest.raises(ValueError, match="non-negative integer"):
        DnaCompactSeqCodec._decode_matches([], expected_length, None)


@pytest.mark.parametrize(
    "records,expected_length,reference",
    [
        ([object()], 0, None),
        ([DnaCompactSeqCodec._Literal(b"")], 0, None),
        ([DnaCompactSeqCodec._Literal(b"ac")], 1, None),
        ([DnaCompactSeqCodec._Match(-1, 12, False)], 12, b"a" * 12),
        ([DnaCompactSeqCodec._Match(0, 11, False)], 11, b"a" * 12),
        ([DnaCompactSeqCodec._Match(0, 12, 1)], 12, b"a" * 12),
        ([DnaCompactSeqCodec._Match(0, 12, False)], 11, b"a" * 12),
        ([DnaCompactSeqCodec._Match(1, 12, False)], 12, b"a" * 12),
        ([DnaCompactSeqCodec._Match(0, 12, True)], 12, b"a" * 12),
        ([DnaCompactSeqCodec._Match(0, 12, False)], 12, None),
        ([DnaCompactSeqCodec._Literal(b"a")], 2, None),
    ],
)
def test_first_pass_rejects_invalid_records(records, expected_length, reference):
    """Test first pass rejects invalid records."""
    with pytest.raises(ValueError):
        DnaCompactSeqCodec._decode_matches(records, expected_length, reference)


def test_first_pass_rejects_reverse_match_containing_uracil():
    """Test first pass rejects reverse match containing uracil."""
    records = [
        DnaCompactSeqCodec._Literal(b"u" * 12),
        DnaCompactSeqCodec._Match(0, 12, True),
    ]
    with pytest.raises(ValueError, match="uracil"):
        DnaCompactSeqCodec._decode_matches(records, 24, None)


def test_first_pass_rejects_match_outside_sliding_window():
    """Test first pass rejects match outside sliding window."""
    records = [
        DnaCompactSeqCodec._Literal(b"a" * 4097),
        DnaCompactSeqCodec._Match(0, 12, False),
    ]
    with pytest.raises(ValueError, match="sliding window"):
        DnaCompactSeqCodec._decode_matches(records, 4109, None)
