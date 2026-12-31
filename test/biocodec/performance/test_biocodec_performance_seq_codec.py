"""Measure reference-based SeqCodec workloads with reproducible inputs."""

# Benchmark baselines intentionally measure private index-building operations.
# pylint: disable=protected-access

import platform
import random
import statistics
import time
import tracemalloc
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pyinstrument
import pytest

from gen_epix.biocodec import DnaCompactSeqCodec, JdnaSeqCodec
from gen_epix.biocodec.seq.jdna.sparse_index import SparseIndex

pytestmark = pytest.mark.performance

# REFERENCE_LENGTH = 5_000_000
# SEQUENCE_COUNT = 30
# MUTATION_COUNT = 10_000
# AMBIGUOUS_MUTATION_COUNT = 100
# INDEL_COUNT = 10
# INDEL_LENGTH = 1_000
# CONTIG_COUNT = 100
# MIN_CONTIG_LENGTH = 500
# SEED = 4500

REFERENCE_LENGTH = 1000_000
SEQUENCE_COUNT = 5
MUTATION_COUNT = 10000
AMBIGUOUS_MUTATION_COUNT = 10
INDEL_COUNT = 10
INDEL_LENGTH = 10
CONTIG_COUNT = 10
MIN_CONTIG_LENGTH = 500
SEED = 4500

_BASES = "acgt"
_AMBIGUOUS_BASES = "uryswkmbdhvn"
_BASE_TRANSLATION = bytes(_BASES.encode("ascii")[x % 4] for x in range(256))


class _Mutation(NamedTuple):
    position: int
    base: str


class _Insertion(NamedTuple):
    position: int
    sequence: str


class _BenchmarkSequence(NamedTuple):
    contigs: tuple[str, ...]
    mutations: tuple[_Mutation, ...]
    insertions: tuple[_Insertion, ...]
    deletions: tuple[int, ...]


_CASE_NAMES = (
    "smoke",
    "collinear_5m",
    "rotation",
    "reverse",
    "inversion",
    "swap",
    "insertion",
    "deletion",
    "shuffled_contigs",
    "repeat",
    "iupac",
    "divergence_1",
    "divergence_5",
    "divergence_10",
    "divergence_20",
)


@pytest.fixture(scope="module")
def _profile_benchmark() -> Iterator[tuple[set[str], pyinstrument.Profiler]]:
    completed_modes: set[str] = set()
    profiler = pyinstrument.Profiler()
    try:
        yield completed_modes, profiler
    finally:
        if profiler.is_running:
            profiler.stop()
        if profiler.last_session is None:
            profiler.start()
            profiler.stop()
        report_directory = Path(__file__).resolve().parents[3] / "tmp"
        report_directory.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        partial = "" if completed_modes == set(_CASE_NAMES) else ".partial"
        report_path = report_directory / (
            f"{Path(__file__).stem}.report{partial}.{timestamp}.html"
        )
        with report_path.open("x", encoding="utf-8") as report:
            report.write(profiler.output_html())
        print(f"Pyinstrument report: {report_path}")


@pytest.fixture(scope="module")
def _benchmark_reference() -> str:
    return _generate_reference()


def _random_dna(rng: random.Random, length: int) -> str:
    return rng.randbytes(length).translate(_BASE_TRANSLATION).decode("ascii")


def _generate_reference() -> str:
    return _random_dna(random.Random(SEED), REFERENCE_LENGTH)


def _contig_lengths() -> tuple[int, ...]:
    # Integer geometric weights avoid platform-dependent rounding.
    weights = [94**i * 100 ** (CONTIG_COUNT - 1 - i) for i in range(CONTIG_COUNT)]
    total_weight = sum(weights)
    lengths = [REFERENCE_LENGTH * weight // total_weight for weight in weights]
    for i in range(REFERENCE_LENGTH - sum(lengths)):
        lengths[i] += 1
    if lengths[-1] < MIN_CONTIG_LENGTH:
        raise ValueError("The geometric contigs do not satisfy the minimum length")
    return tuple(lengths)


def _apply_events(
    reference: str,
    mutations: tuple[_Mutation, ...],
    insertions: tuple[_Insertion, ...],
    deletions: tuple[int, ...],
) -> str:
    mutation_map = dict(mutations)
    insertion_map = dict(insertions)
    deletion_positions = set(deletions)
    pieces: list[str] = []
    cursor = 0
    for position in sorted(
        mutation_map.keys() | insertion_map.keys() | deletion_positions
    ):
        pieces.append(reference[cursor:position])
        if position in deletion_positions:
            cursor = position + INDEL_LENGTH
        elif position in mutation_map:
            pieces.append(mutation_map[position])
            cursor = position + 1
        else:
            pieces.append(insertion_map[position])
            cursor = position
    pieces.append(reference[cursor:])
    return "".join(pieces)


def _generate_sample(
    reference: str, rng: random.Random, contig_lengths: tuple[int, ...]
) -> _BenchmarkSequence:
    # Shift sampled starts to obtain non-overlapping deletions in reference coordinates.
    deletions = tuple(
        position + i * (INDEL_LENGTH - 1)
        for i, position in enumerate(
            sorted(
                rng.sample(
                    range(REFERENCE_LENGTH - INDEL_COUNT * (INDEL_LENGTH - 1)),
                    INDEL_COUNT,
                )
            )
        )
    )

    def is_retained(position: int) -> bool:
        return all(
            position < start or position >= start + INDEL_LENGTH for start in deletions
        )

    mutation_positions: set[int] = set()
    while len(mutation_positions) < MUTATION_COUNT:
        position = rng.randrange(REFERENCE_LENGTH)
        if is_retained(position):
            mutation_positions.add(position)
    ambiguous_indices = set(rng.sample(range(MUTATION_COUNT), AMBIGUOUS_MUTATION_COUNT))
    mutations = tuple(
        _Mutation(
            position,
            rng.choice(
                _AMBIGUOUS_BASES
                if i in ambiguous_indices
                else _BASES.replace(reference[position], "")
            ),
        )
        for i, position in enumerate(sorted(mutation_positions))
    )

    insertion_positions: set[int] = set()
    while len(insertion_positions) < INDEL_COUNT:
        position = rng.randrange(REFERENCE_LENGTH + 1)
        if position not in mutation_positions and is_retained(position):
            insertion_positions.add(position)
    insertions = tuple(
        _Insertion(position, _random_dna(rng, INDEL_LENGTH))
        for position in sorted(insertion_positions)
    )
    sequence = _apply_events(reference, mutations, insertions, deletions)

    contigs = []
    cursor = 0
    for length in contig_lengths:
        contigs.append(sequence[cursor : cursor + length])
        cursor += length
    return _BenchmarkSequence(tuple(contigs), mutations, insertions, deletions)


def _generate_samples(reference: str) -> Iterator[_BenchmarkSequence]:
    rng = random.Random(SEED + 1)
    lengths = _contig_lengths()
    for _ in range(SEQUENCE_COUNT):
        yield _generate_sample(reference, rng, lengths)


@pytest.mark.skip(reason="DNA-COMPACT is not part of the JDNA performance baseline")
def test_dna_compact_reference_free(
    _profile_benchmark: tuple[set[str], pyinstrument.Profiler],
    _benchmark_reference: str,
) -> None:
    """Round-trip every benchmark contig without a reference."""
    count = 0
    for sample in _generate_samples(_benchmark_reference):
        contigs = list(sample.contigs)
        assert len(contigs) == CONTIG_COUNT
        frames = DnaCompactSeqCodec.encode_many(contigs)
        assert DnaCompactSeqCodec.decode_many(frames) == contigs
        count += 1
    assert count == SEQUENCE_COUNT
    _profile_benchmark[0].add("reference_free")


@pytest.mark.skip(reason="DNA-COMPACT is not part of the JDNA performance baseline")
def test_dna_compact_reference_based(
    _profile_benchmark: tuple[set[str], pyinstrument.Profiler],
    _benchmark_reference: str,
) -> None:
    """Round-trip every benchmark contig against the original reference."""
    count = 0
    for sample in _generate_samples(_benchmark_reference):
        contigs = list(sample.contigs)
        assert len(contigs) == CONTIG_COUNT
        frames = DnaCompactSeqCodec.encode_many(contigs, ref_seq=_benchmark_reference)
        assert (
            DnaCompactSeqCodec.decode_many(frames, ref_seq=_benchmark_reference)
            == contigs
        )
        count += 1
    assert count == SEQUENCE_COUNT
    _profile_benchmark[0].add("reference_based")


# Each branch is one explicit benchmark fixture scenario.
# pylint: disable=too-many-return-statements,too-many-branches
def _workload(
    name: str,
) -> tuple[str, list[str]]:
    if name == "collinear_5m":
        reference = _random_dna(random.Random(SEED), 5_000_000)
        return reference, [reference]
    reference = _random_dna(random.Random(SEED), REFERENCE_LENGTH)
    if name == "smoke":
        return reference, [
            contig
            for sample in _generate_samples(reference)
            for contig in sample.contigs
        ]
    generator = random.Random(SEED + _CASE_NAMES.index(name))
    complement = str.maketrans("acgt", "tgca")
    if name == "rotation":
        return reference, [reference[3701:] + reference[:3701]]
    if name == "reverse":
        return reference, [reference.translate(complement)[::-1]]
    if name == "inversion":
        return reference, [
            reference[:2500]
            + reference[2500:7500].translate(complement)[::-1]
            + reference[7500:]
        ]
    if name == "swap":
        return reference, [
            reference[5000:7500]
            + reference[2500:5000]
            + reference[:2500]
            + reference[7500:]
        ]
    if name == "insertion":
        return reference, [
            reference[:5000] + _random_dna(generator, 1000) + reference[5000:]
        ]
    if name == "deletion":
        return reference, [reference[:4500] + reference[5500:]]
    if name == "shuffled_contigs":
        contigs = [reference[pos : pos + 1000] for pos in range(0, 10000, 1000)]
        generator.shuffle(contigs)
        return reference, contigs
    if name == "repeat":
        reference = "acgt" * 2500
        return reference, [reference[:5000] + "u" + reference[5001:]]
    if name == "iupac":
        return reference, [("acgturyswkmbdhvn" * 625)]
    if name.startswith("divergence_"):
        rate = int(name.removeprefix("divergence_"))
        sequence = list(reference)
        for pos in generator.sample(
            range(len(reference)), len(reference) * rate // 100
        ):
            sequence[pos] = generator.choice(_BASES.replace(reference[pos], ""))
        return reference, ["".join(sequence)]
    raise ValueError(f"Unknown workload {name}")


# This benchmark deliberately keeps related timing, memory and index metrics together.
# pylint: enable=too-many-return-statements,too-many-branches
# pylint: disable=too-many-locals,too-many-statements
@pytest.mark.parametrize("name", _CASE_NAMES)
def test_jdna_reference_based(
    name: str, _profile_benchmark: tuple[set[str], pyinstrument.Profiler]
) -> None:
    """Measure and verify a single independently generated JDNA workload."""
    completed, profiler = _profile_benchmark
    reference, targets = _workload(name)
    total_bases = sum(map(len, targets))
    encode_times = []
    decode_times = []
    for _ in range(2):
        started = time.perf_counter()
        frames = JdnaSeqCodec.encode_many(targets, reference)
        encode_times.append(time.perf_counter() - started)
        started = time.perf_counter()
        decoded = JdnaSeqCodec.decode_many(frames, reference)
        decode_times.append(time.perf_counter() - started)
        assert decoded == targets

    tracemalloc.start()
    try:
        memory_frames = JdnaSeqCodec.encode_many(targets, reference)
        assert JdnaSeqCodec.decode_many(memory_frames, reference) == targets
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    profiler.start()
    try:
        profiled_frames = JdnaSeqCodec.encode_many(targets, reference)
        assert JdnaSeqCodec.decode_many(profiled_frames, reference) == targets
    finally:
        profiler.stop()

    reference_bytes = reference.encode("ascii")
    target_bytes = [target.encode("ascii") for target in targets]
    batch_index = SparseIndex(reference_bytes, codec=JdnaSeqCodec)
    started = time.perf_counter()
    for target in target_bytes:
        JdnaSeqCodec._encode_records(target, reference_bytes, batch_index)
    cold_batch_seconds = time.perf_counter() - started
    index_built = (
        batch_index.positions is not None or batch_index.canonical_positions is not None
    )
    started = time.perf_counter()
    for target in target_bytes:
        JdnaSeqCodec._encode_records(target, reference_bytes, batch_index)
    reused_batch_seconds = time.perf_counter() - started

    sparse_index = SparseIndex(reference_bytes, codec=JdnaSeqCodec)
    started = time.perf_counter()
    sparse_index.get_positions()
    cold_index_seconds = time.perf_counter() - started
    started = time.perf_counter()
    sparse_index.get_positions()
    reused_index_seconds = time.perf_counter() - started
    started = time.perf_counter()
    sparse_index.get_canonical_positions()
    cold_reverse_index_seconds = time.perf_counter() - started
    started = time.perf_counter()
    sparse_index.get_canonical_positions()
    reused_reverse_index_seconds = time.perf_counter() - started
    tracemalloc.start()
    try:
        measured_index = SparseIndex(reference.encode("ascii"), codec=JdnaSeqCodec)
        measured_index.get_positions()
        _, index_peak_bytes = tracemalloc.get_traced_memory()
        measured_index.get_canonical_positions()
        _, combined_index_peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    frame_bytes = sum(map(len, frames))
    transport_bytes = sum(4 * ((len(frame) + 2) // 3) for frame in frames)
    metrics = {
        "codec": "JDNA",
        "case": name,
        "seed": SEED,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "bases": total_bases,
        "frames": frame_bytes,
        "base64": transport_bytes,
        "bpb": round(8 * frame_bytes / total_bases, 4),
        "compression_ratio_pct": round(100 * frame_bytes / total_bases, 4),
        "encode_bases_s": round(total_bases / statistics.median(encode_times), 2),
        "decode_bases_s": round(total_bases / statistics.median(decode_times), 2),
        "peak_bytes": peak,
        "cold_index_s": round(cold_index_seconds, 6),
        "reused_index_s": round(reused_index_seconds, 6),
        "batch_index_built": index_built,
        "cold_batch_s": round(cold_batch_seconds, 6),
        "reused_batch_s": round(reused_batch_seconds, 6),
        "index_peak_bytes": index_peak_bytes,
        "cold_reverse_index_s": round(cold_reverse_index_seconds, 6),
        "reused_reverse_index_s": round(reused_reverse_index_seconds, 6),
        "combined_index_peak_bytes": combined_index_peak_bytes,
    }
    print(metrics)
    completed.add(name)
