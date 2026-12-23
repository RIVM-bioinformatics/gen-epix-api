"""Generate and validate the DNA-COMPACT benchmark dataset."""

import random
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

import pyinstrument
import pytest

from gen_epix.util.seq_codec.dna_compact import DnaCompactSeqCodec

# REFERENCE_LENGTH = 5_000_000
# SEQUENCE_COUNT = 30
# MUTATION_COUNT = 10_000
# AMBIGUOUS_MUTATION_COUNT = 100
# INDEL_COUNT = 10
# INDEL_LENGTH = 1_000
# CONTIG_COUNT = 100
# MIN_CONTIG_LENGTH = 500
# SEED = 4500

REFERENCE_LENGTH = 10_000
SEQUENCE_COUNT = 5
MUTATION_COUNT = 100
AMBIGUOUS_MUTATION_COUNT = 10
INDEL_COUNT = 1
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


@pytest.fixture(scope="module")
def _profile_benchmark() -> Iterator[set[str]]:
    completed_modes: set[str] = set()
    profiler = pyinstrument.Profiler()
    profiler.start()
    try:
        yield completed_modes
    finally:
        profiler.stop()
        report_directory = Path(__file__).resolve().parents[3] / "tmp"
        report_directory.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        partial = (
            ""
            if completed_modes == {"reference_free", "reference_based"}
            else ".partial"
        )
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


def test_dna_compact_reference_free(
    _profile_benchmark: set[str], _benchmark_reference: str
) -> None:
    """Round-trip every benchmark contig without a reference."""
    count = 0
    for sample in _generate_samples(_benchmark_reference):
        contigs = list(sample.contigs)
        assert len(contigs) == CONTIG_COUNT
        frames = DnaCompactSeqCodec.encode(contigs)
        assert DnaCompactSeqCodec.decode(frames) == contigs
        count += 1
    assert count == SEQUENCE_COUNT
    _profile_benchmark.add("reference_free")


def test_dna_compact_reference_based(
    _profile_benchmark: set[str], _benchmark_reference: str
) -> None:
    """Round-trip every benchmark contig against the original reference."""
    count = 0
    for sample in _generate_samples(_benchmark_reference):
        contigs = list(sample.contigs)
        assert len(contigs) == CONTIG_COUNT
        frames = DnaCompactSeqCodec.encode(contigs, ref_seq=_benchmark_reference)
        assert (
            DnaCompactSeqCodec.decode(frames, ref_seq=_benchmark_reference) == contigs
        )
        count += 1
    assert count == SEQUENCE_COUNT
    _profile_benchmark.add("reference_based")
