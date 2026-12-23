"""Generate and validate the DNA-COMPACT benchmark dataset."""

import random
from collections.abc import Iterator
from typing import NamedTuple

REFERENCE_LENGTH = 5_000_000
SEQUENCE_COUNT = 30
MUTATION_COUNT = 10_000
AMBIGUOUS_MUTATION_COUNT = 100
INDEL_COUNT = 10
INDEL_LENGTH = 1_000
CONTIG_COUNT = 100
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


def test_benchmark_dataset_matches_specification() -> None:
    """Verify every generated event and contig at the requested benchmark scale."""
    reference = _generate_reference()
    assert len(reference) == 5_000_000
    assert set(reference) == set("acgt")
    assert _generate_reference() == reference

    first_sample = next(_generate_samples(reference))
    signatures: set[tuple[_Mutation, ...]] = set()
    count = 0
    for sample in _generate_samples(reference):
        if count == 0:
            assert sample == first_sample
        count += 1
        assert sample.mutations not in signatures
        signatures.add(sample.mutations)
        assert len(sample.mutations) == 10_000
        assert len({mutation.position for mutation in sample.mutations}) == 10_000
        assert all(
            0 <= mutation.position < len(reference)
            and mutation.base != reference[mutation.position]
            and mutation.base in "acgturyswkmbdhvn"
            for mutation in sample.mutations
        )
        assert sum(mutation.base not in "acgt" for mutation in sample.mutations) == 100

        assert len(sample.deletions) == 10
        assert all(
            0 <= position <= len(reference) - 1_000 for position in sample.deletions
        )
        assert all(
            first + 1_000 <= second
            for first, second in zip(sample.deletions, sample.deletions[1:])
        )
        assert len(sample.insertions) == 10
        assert len({insertion.position for insertion in sample.insertions}) == 10
        assert all(
            0 <= insertion.position <= len(reference)
            and len(insertion.sequence) == 1_000
            and set(insertion.sequence) <= set("acgt")
            for insertion in sample.insertions
        )
        assert all(
            not start <= position < start + 1_000
            for start in sample.deletions
            for position in (
                [mutation.position for mutation in sample.mutations]
                + [insertion.position for insertion in sample.insertions]
            )
        )
        assert not {x.position for x in sample.mutations} & {
            x.position for x in sample.insertions
        }

        assert len(sample.contigs) == 100
        lengths = [len(contig) for contig in sample.contigs]
        assert sum(lengths) == 5_000_000
        assert min(lengths) >= 500
        assert all(
            first >= second and abs(100 * second - 94 * first) <= 194
            for first, second in zip(lengths, lengths[1:])
        )

        expected = bytearray(reference, "ascii")
        events = (
            [(x.position, "mutation", x.base) for x in sample.mutations]
            + [(x.position, "insertion", x.sequence) for x in sample.insertions]
            + [(x, "deletion", "") for x in sample.deletions]
        )
        for position, event_type, value in sorted(events, reverse=True):
            if event_type == "mutation":
                expected[position] = ord(value)
            elif event_type == "insertion":
                expected[position:position] = value.encode("ascii")
            else:
                del expected[position : position + 1_000]
        assert "".join(sample.contigs).encode("ascii") == expected

    assert count == 30
