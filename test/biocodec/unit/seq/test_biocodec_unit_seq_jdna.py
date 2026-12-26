import gzip
import hashlib
import inspect
import random
from uuid import UUID

import pytest

from gen_epix.biocodec import JdnaSeqCodec
from gen_epix.biocodec.seq import jdna


def make_frame(records: bytes, target: bytes, reference: bytes) -> bytes:
    payload = gzip.compress(records, mtime=0)
    header = JdnaSeqCodec._HEADER.pack(
        JdnaSeqCodec.CODEC_ID.value.to_bytes(4, "big"),
        1,
        1,
        len(target),
        len(payload),
        hashlib.sha256(target).digest(),
        hashlib.sha256(reference).digest(),
    )
    content = header + payload
    return content + hashlib.sha256(content).digest()


def test_codec_internals_are_class_scoped():
    assert not [
        name
        for name in vars(jdna)
        if name.startswith("_") and not name.startswith("__")
    ]
    assert {
        name
        for name, value in vars(jdna).items()
        if (inspect.isfunction(value) or inspect.isclass(value))
        and value.__module__ == jdna.__name__
    } == {"JdnaSeqCodec"}


@pytest.mark.parametrize("reference", ["", "ACGTURYSWKMBDHVN" * 4])
def test_round_trip_independent_frames(reference):
    sequences = ["ACGTURYSWKMBDHVN", "", "uUtT", "nnn", "aaaccc"]
    frames = JdnaSeqCodec.encode_many(sequences, reference)
    assert JdnaSeqCodec.decode_many(frames, reference.lower()) == [
        sequence.lower() for sequence in sequences
    ]
    assert JdnaSeqCodec.encode_many([], reference) == []
    assert JdnaSeqCodec.decode_many([], reference) == []
    info = JdnaSeqCodec.get_seq_info(frames[0])
    assert info.length == 16
    assert info.seq_id == UUID(
        bytes=hashlib.sha256(sequences[0].lower().encode()).digest()[:16]
    )
    assert info.ref_seq_id == UUID(
        bytes=hashlib.sha256(reference.lower().encode()).digest()[:16]
    )
    assert JdnaSeqCodec.get_ref_seq_id(frames[0]) == info.ref_seq_id


@pytest.mark.parametrize(
    ("target", "records"),
    [
        (b"acgtacga", "000008"),
        (b"acgaacga", "0000030100000004"),
        (b"acgttacga", "000004020130000004"),
        (b"acgacga", "000003000204"),
        (b"nnacgtacgau", "03020f000008020140"),
        (b"ur", "020245"),
    ],
)
def test_worked_traces(monkeypatch, target, records):
    monkeypatch.setattr(JdnaSeqCodec, "_SEED", 3)
    reference = b"acgtacga"
    expected = bytes.fromhex(records)
    assert JdnaSeqCodec.decode_many(
        [make_frame(expected, target, reference)], reference.decode()
    ) == [target.decode()]
    encoded = JdnaSeqCodec._encode_records(target, reference)
    assert JdnaSeqCodec.decode_many(
        [make_frame(encoded, target, reference)], reference.decode()
    ) == [target.decode()]


@pytest.mark.parametrize(
    ("target", "expected"),
    [(b"n", "0201f0"), (b"nn", "0202ff"), (b"nnn", "03030f")],
)
def test_short_n_runs_use_the_cheapest_record(target, expected):
    assert JdnaSeqCodec._encode_records(target, b"") == bytes.fromhex(expected)


@pytest.mark.parametrize(
    ("prefix", "expected"),
    [
        (b"t", "0103000016"),
        (b"tt", "020233000416"),
    ],
)
def test_snp_competes_with_packed_literal(prefix, expected):
    target = prefix + b"a" * 22
    records = bytearray()

    ref_cursor, pending = JdnaSeqCodec._emit_match(
        records, target, 0, len(prefix), 0, len(prefix), 22, reverse=False, snp=True
    )

    assert records == bytes.fromhex(expected)
    assert ref_cursor == len(target)
    assert pending == len(target)
    reference = b"c" * len(prefix) + b"a" * 22
    assert JdnaSeqCodec.decode_many(
        [make_frame(records, target, reference)], reference.decode()
    ) == [target.decode()]


@pytest.mark.parametrize(
    ("ref_pos", "expected", "cursor", "pending"),
    [(63, b"\x00\x7e\x02", 65, 2), (64, b"", 0, 0), (500, b"", 0, 0)],
)
def test_short_copy_accounts_for_offset_size(ref_pos, expected, cursor, pending):
    records = bytearray()

    result = JdnaSeqCodec._emit_match(
        records, b"aa", 0, 0, 0, ref_pos, 2, reverse=False
    )

    assert records == expected
    assert result == (cursor, pending)


def test_indexed_match_and_block_cursor(monkeypatch):
    assert JdnaSeqCodec._encode_records(
        b"c" * 22, b"a" * 150 + b"c" * 22
    ) == bytes.fromhex("00ac0216")
    monkeypatch.setattr(JdnaSeqCodec, "_SEED", 3)
    monkeypatch.setattr(JdnaSeqCodec, "_BLOCK_SIZE", 4)
    assert JdnaSeqCodec._encode_records(b"acgtacga", b"acgtacga") == bytes.fromhex(
        "000004000004"
    )


def test_seed_search_preserves_baseline_order_and_window_boundaries(monkeypatch):
    monkeypatch.setattr(JdnaSeqCodec, "_SEED", 3)
    monkeypatch.setattr(JdnaSeqCodec, "_LOCAL_WINDOW", 6)
    monkeypatch.setattr(JdnaSeqCodec, "_INDEX_WINDOW", 9)
    generator = random.Random(4500)
    for _ in range(500):
        target = bytes(generator.choices(b"acgt", k=generator.randrange(20)))
        reference = bytes(generator.choices(b"acgt", k=generator.randrange(20)))
        end = generator.randrange(len(target) + 1)
        cursor = generator.randrange(end + 1)
        ref_cursor = generator.randrange(len(reference) + 1)

        def equal(target_pos, ref_pos):
            return (
                target_pos + 3 <= end
                and ref_pos + 3 <= len(reference)
                and target[target_pos : target_pos + 3]
                == reference[ref_pos : ref_pos + 3]
            )

        expected = None
        if equal(cursor, ref_cursor):
            expected = (cursor, ref_cursor, False)
        elif equal(cursor + 1, ref_cursor + 1):
            expected = (cursor + 1, ref_cursor + 1, True)
        else:
            for target_pos in range(cursor, min(cursor + 6, end) - 2):
                for ref_pos in range(
                    ref_cursor, min(ref_cursor + 6, len(reference)) - 2
                ):
                    if equal(target_pos, ref_pos):
                        expected = (target_pos, ref_pos, False)
                        break
                if expected is not None:
                    break
            if expected is None:
                for ref_pos in range(
                    ref_cursor, min(ref_cursor + 9, len(reference)) - 2
                ):
                    if equal(cursor, ref_pos):
                        expected = (cursor, ref_pos, False)
                        break

        assert (
            JdnaSeqCodec._Matcher(target, reference).find_seed(cursor, ref_cursor, end)
            == expected
        )


def test_repeated_seed_search_matches_fresh_matchers(monkeypatch):
    monkeypatch.setattr(JdnaSeqCodec, "_SEED", 3)
    monkeypatch.setattr(JdnaSeqCodec, "_LOCAL_WINDOW", 6)
    monkeypatch.setattr(JdnaSeqCodec, "_INDEX_WINDOW", 9)
    generator = random.Random(4501)
    for _ in range(100):
        target = bytes(generator.choices(b"acgt", k=30))
        reference = bytes(generator.choices(b"acgt", k=20))
        matcher = JdnaSeqCodec._Matcher(target, reference)
        positions = [(cursor, 0, len(target)) for cursor in range(len(target) + 1)]
        positions += [
            (
                generator.randrange(end + 1),
                generator.randrange(len(reference) + 1),
                end,
            )
            for end in (generator.randrange(len(target) + 1) for _ in range(50))
        ]
        for cursor, ref_cursor, end in positions:
            expected = JdnaSeqCodec._Matcher(target, reference).find_seed(
                cursor, ref_cursor, end
            )
            assert matcher.find_seed(cursor, ref_cursor, end) == expected


def test_sparse_relocation_is_lazy_and_reuses_reference_index():
    generator = random.Random(4500)
    reference = bytes(generator.choices(b"acgt", k=4096))
    sparse_index = JdnaSeqCodec._SparseIndex(reference)

    JdnaSeqCodec._encode_records(reference, reference, sparse_index)
    initial_positions = sparse_index.positions
    assert initial_positions is None

    target = reference[2048:]
    records = JdnaSeqCodec._encode_records(target, reference, sparse_index)
    assert records == bytes.fromhex("0080208010")
    assert JdnaSeqCodec.decode_many(
        [make_frame(records, target, reference)], reference.decode()
    ) == [target.decode()]
    positions = sparse_index.positions
    assert positions is not None

    target = reference[1024:]
    records = JdnaSeqCodec._encode_records(target, reference, sparse_index)
    assert sparse_index.positions is positions
    assert JdnaSeqCodec.decode_many(
        [make_frame(records, target, reference)], reference.decode()
    ) == [target.decode()]


def test_initial_nearby_alignment_does_not_build_global_indexes():
    generator = random.Random(4507)
    reference = bytes(generator.choices(b"acgt", k=5000))
    target = (
        bytes(97 if symbol != 97 else 99 for symbol in reference[:2]) + reference[2:]
    )
    sparse_index = JdnaSeqCodec._SparseIndex(reference)

    records = JdnaSeqCodec._encode_records(target, reference, sparse_index)

    assert sparse_index.positions is None
    assert sparse_index.canonical_positions is None
    assert JdnaSeqCodec.decode_many(
        [make_frame(records, target, reference)], reference.decode()
    ) == [target.decode()]


def test_sparse_index_caps_repeated_seed_occurrences():
    sparse_index = JdnaSeqCodec._SparseIndex(b"a" * 2048)
    positions = sparse_index.get_positions()

    assert positions[b"a" * 19] == list(range(0, 512, 64))


def test_sparse_relocation_prefers_nearby_neighborhood():
    generator = random.Random(4506)
    reference = bytearray(generator.choices(b"acgt", k=30000))
    seed = bytes(reference[128:147])
    reference[20032:20051] = seed
    target = seed + b"n" * 20
    sparse_index = JdnaSeqCodec._SparseIndex(bytes(reference))

    match, _ = sparse_index.find(target, 0, 21000, len(target))

    assert match is not None
    assert match[:2] == (0, 20032)


def test_circular_origin_preserves_short_boundary_fragment_as_copy():
    generator = random.Random(4500)
    reference = bytes(generator.choices(b"acgt", k=512))
    target = reference[509:] + reference[:509]
    expected = bytes.fromhex("00fa070300ff07fd03")

    assert JdnaSeqCodec._encode_records(target, reference) == expected
    assert JdnaSeqCodec.decode_many(
        [make_frame(expected, target, reference)], reference.decode()
    ) == [target.decode()]


def test_circular_anchor_verifies_the_entire_target():
    generator = random.Random(4501)
    reference = bytes(generator.choices(b"acgt", k=512))
    rotated = reference[509:] + reference[:509]
    target = rotated[:300] + b"n" + rotated[301:]

    assert (
        JdnaSeqCodec._encode_initial_anchor(
            target, JdnaSeqCodec._SparseIndex(reference)
        )
        is None
    )
    assert JdnaSeqCodec.decode_many(
        JdnaSeqCodec.encode_many([target.decode()], reference.decode()),
        reference.decode(),
    ) == [target.decode()]


@pytest.mark.parametrize("internal", [False, True])
def test_reverse_complement_relocation(internal):
    generator = random.Random(4502)
    reference = "".join(generator.choices("acgt", k=4096))
    complement = str.maketrans("acgt", "tgca")
    if internal:
        target = (
            reference[:1024]
            + reference[1024:3072].translate(complement)[::-1]
            + reference[3072:]
        )
    else:
        target = reference.translate(complement)[::-1]

    frames = JdnaSeqCodec.encode_many([target], reference)

    assert JdnaSeqCodec.decode_many(frames, reference) == [target]
    assert len(frames[0]) < 300


def test_reverse_complement_preserves_iupac_and_literal_u():
    generator = random.Random(4503)
    reference = "".join(generator.choices("acgturyswkmbdhvn", k=4096))
    complement = str.maketrans("acgturyswkmbdhvn", "tgcaayrswmkvhdbn")
    reverse = reference.translate(complement)[::-1]
    target = reverse[:2048] + "u" + reverse[2049:]

    frames = JdnaSeqCodec.encode_many([reverse, target], reference)

    assert JdnaSeqCodec.decode_many(frames, reference) == [reverse, target]
    assert len(frames[0]) < 400
    assert len(frames[1]) < 400


def test_independent_contigs_choose_forward_reverse_and_short_literal():
    generator = random.Random(4504)
    reference = "".join(generator.choices("acgt", k=4096))
    complement = str.maketrans("acgt", "tgca")
    targets = [
        reference[3000:3500],
        reference[1200:1800].translate(complement)[::-1],
        reference[45:54],
    ]

    frames = JdnaSeqCodec.encode_many(targets, reference)

    assert JdnaSeqCodec.decode_many(frames, reference) == targets
    opcodes = [
        gzip.decompress(JdnaSeqCodec._unpack_frame(frame, None)[3])[0]
        for frame in frames
    ]
    assert opcodes == [0, 4, 2]


@pytest.mark.parametrize("insertion", [False, True])
def test_large_indels_resynchronize(insertion):
    generator = random.Random(4505)
    reference = "".join(generator.choices("acgt", k=12000))
    if insertion:
        extra = "".join(generator.choices("acgt", k=1500))
        target = reference[:5000] + extra + reference[5000:]
    else:
        target = reference[:5000] + reference[7200:]

    frames = JdnaSeqCodec.encode_many([target], reference)

    assert JdnaSeqCodec.decode_many(frames, reference) == [target]
    assert len(frames[0]) < (900 if insertion else 300)


@pytest.mark.parametrize("prefix_length", [1045, 1046, 1047])
def test_match_extension_stops_at_chunk_boundaries(prefix_length):
    reference = b"a" * prefix_length + b"c" + b"a" * 100
    target = b"a" * prefix_length + b"g" + b"a" * 100
    prefix_size = bytes(((prefix_length % 128) | 128, prefix_length // 128))
    expected = b"\x00\x00" + prefix_size + b"\x01\x02\x00\x00\x64"

    assert JdnaSeqCodec._encode_records(target, reference) == expected
    assert JdnaSeqCodec.decode_many(
        [make_frame(expected, target, reference)], reference.decode()
    ) == [target.decode()]


def test_literal_and_reverse_copy_wire_examples():
    assert JdnaSeqCodec.decode_many(
        [make_frame(bytes.fromhex("020304f0"), b"aun", b"")], ""
    ) == ["aun"]
    assert JdnaSeqCodec.decode_many(
        [make_frame(bytes.fromhex("040004"), b"acgt", b"acgt")], "acgt"
    ) == ["acgt"]
    assert JdnaSeqCodec.decode_many(
        [make_frame(bytes.fromhex("040010"), b"nbdhvkmwsryaacgt", b"acgturyswkmbdhvn")],
        "acgturyswkmbdhvn",
    ) == ["nbdhvkmwsryaacgt"]


@pytest.mark.parametrize("length", [8191, 8192, 8193])
def test_literal_packing_across_chunk_boundary(length):
    sequence = (b"acgt" * ((length + 3) // 4))[:length]
    hexadecimal = ("0123" * ((length + 3) // 4))[:length]
    if length % 2:
        hexadecimal += "0"
    expected = b"\x02" + bytes(((length % 128) | 128, length // 128))
    expected += bytes.fromhex(hexadecimal)
    records = bytearray()

    JdnaSeqCodec._literal(records, sequence)

    assert records == expected
    assert JdnaSeqCodec.decode_many([make_frame(expected, sequence, b"")], "") == [
        sequence.decode()
    ]


def test_literal_padding_is_rejected_after_chunk_boundary():
    sequence = b"a" * 8193
    records = b"\x02\x81\x40" + b"\x00" * 4096 + b"\x01"

    with pytest.raises(ValueError, match="Invalid literal padding"):
        JdnaSeqCodec.decode_many([make_frame(records, sequence, b"")], "")


@pytest.mark.parametrize(
    "sequence", ["x", "xacgt", "acxgt", "acgtx", "a c", "ac-", "ä", "K"]
)
def test_invalid_sequence_symbols(sequence):
    with pytest.raises(ValueError):
        JdnaSeqCodec.encode_many([sequence], "")


def test_gap_filter_and_reference_validation():
    frames = JdnaSeqCodec.encode_many(["A-C-"], "", filter_gaps=True)
    assert JdnaSeqCodec.decode_many(frames, "") == ["ac"]
    with pytest.raises(ValueError):
        JdnaSeqCodec.encode_many([], "a-c", filter_gaps=True)
    for action in (
        lambda: JdnaSeqCodec.encode_many([]),
        lambda: JdnaSeqCodec.decode_many([]),
    ):
        with pytest.raises(ValueError, match="reference"):
            action()
    with pytest.raises(ValueError, match="[Rr]eference"):
        JdnaSeqCodec.decode_many(frames, "a")


@pytest.mark.parametrize("value", [None, "ac", 1])
def test_container_types(value):
    with pytest.raises(TypeError):
        JdnaSeqCodec.encode_many(value, "")
    with pytest.raises(TypeError):
        JdnaSeqCodec.decode_many(value, "")


def test_element_and_flag_types():
    for action in (
        lambda: JdnaSeqCodec.encode_many([b"a"], ""),  # type: ignore[list-item]
        lambda: JdnaSeqCodec.encode_many([], b"a"),  # type: ignore[arg-type]
        lambda: JdnaSeqCodec.decode_many([], b"a"),  # type: ignore[arg-type]
        lambda: JdnaSeqCodec.decode_many(["frame"], ""),  # type: ignore[list-item]
        lambda: JdnaSeqCodec.encode_many([], "", 1),  # type: ignore[arg-type]
        lambda: JdnaSeqCodec.get_seq_info(bytearray()),  # type: ignore[arg-type]
    ):
        with pytest.raises(TypeError):
            action()


@pytest.mark.parametrize("limit", [-1, True, 1.5, "1"])
def test_invalid_limits(limit):
    with pytest.raises(ValueError):
        JdnaSeqCodec.decode_many([], "", limit)


def test_limits_and_frame_integrity():
    frame = JdnaSeqCodec.encode_many(["ac"], "")[0]
    with pytest.raises(ValueError, match="limit"):
        JdnaSeqCodec.decode_many([frame], "", 1)
    for broken in (frame[:-1], frame + b"x", frame[:-1] + bytes((frame[-1] ^ 1,))):
        with pytest.raises(ValueError):
            JdnaSeqCodec.get_seq_info(broken)
    altered = bytearray(frame)
    altered[22] ^= 1
    altered[-32:] = hashlib.sha256(altered[:-32]).digest()
    JdnaSeqCodec.get_seq_info(bytes(altered))
    with pytest.raises(ValueError, match="digest"):
        JdnaSeqCodec.decode_many([bytes(altered)], "")


@pytest.mark.parametrize(
    "records",
    [
        b"\x05",
        b"\x00\x00\x00",
        b"\x00\x01\x01",
        b"\x00\x00\x02",
        b"\x01\x10",
        b"\x01\x00",
        b"\x02\x00",
        b"\x02\x01\x01",
        b"\x02\x80\x00",
        b"\x02" + b"\x80" * 9 + b"\x02",
        b"\x02\x01",
        b"\x03\x01\x10",
        b"\x03\x02\x00",
        b"\x03\x01",
    ],
)
def test_rejects_malformed_records(records):
    with pytest.raises(ValueError):
        JdnaSeqCodec.decode_many([make_frame(records, b"a", b"")], "")


def test_rejects_trailing_or_truncated_gzip():
    frame = JdnaSeqCodec.encode_many(["ac"], "")[0]
    header = list(JdnaSeqCodec._HEADER.unpack_from(frame))
    original_payload = frame[JdnaSeqCodec._HEADER.size : -32]
    for payload in (original_payload[:-1], original_payload + b"x", b"bad"):
        header[4] = len(payload)
        content = JdnaSeqCodec._HEADER.pack(*header) + payload
        malformed = content + hashlib.sha256(content).digest()
        with pytest.raises(ValueError):
            JdnaSeqCodec.decode_many([malformed], "")


def test_streams_literal_across_inflation_chunks():
    target = b"a" * 20_000
    records = bytes.fromhex("02a09c01") + bytes(10_000)
    assert JdnaSeqCodec.decode_many([make_frame(records, target, b"")], "") == [
        target.decode()
    ]


def test_rejects_inflation_beyond_declared_record_bound():
    frame = make_frame(b"\x02" * 22, b"a", b"")
    with pytest.raises(ValueError, match="bound"):
        JdnaSeqCodec.decode_many([frame], "")


@pytest.mark.parametrize(("offset", "value"), [(0, 0), (4, 2), (5, 0)])
def test_rejects_unknown_frame_identifiers(offset, value):
    frame = bytearray(JdnaSeqCodec.encode_many(["a"], "")[0])
    frame[offset] = value
    frame[-32:] = hashlib.sha256(frame[:-32]).digest()
    with pytest.raises(ValueError, match="Unsupported"):
        JdnaSeqCodec.get_seq_info(bytes(frame))


def test_random_round_trips():
    generator = random.Random(4500)
    alphabet = "acgturyswkmbdhvn"
    reference = "".join(generator.choices(alphabet, k=140))
    targets = [
        "".join(generator.choices(alphabet, k=generator.randrange(180)))
        for _ in range(25)
    ] + [reference[:75] + "a" + reference[76:]]
    assert (
        JdnaSeqCodec.decode_many(
            JdnaSeqCodec.encode_many(targets, reference), reference
        )
        == targets
    )
