import json
import sys
from io import StringIO
from typing import Any
from uuid import UUID, uuid4

import pytest
from Bio import Phylo
from Bio.Phylo.BaseTree import Clade, Tree

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.exc import InvalidArgumentsError
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.services.seq.calculate_phylogenetic_tree import (
    seq_service_calculate_phylogenetic_tree,
)
from gen_epix.seqdb.sparse_tree_calculator import SparseTreeCalculator

# Ruff groups the repository's test package with first-party imports.
# pylint: disable-next=wrong-import-order
from test.util.mock_compat import Mock


def _mock_uow() -> Mock:
    uow: Mock = Mock(spec=BaseUnitOfWork)
    uow.__enter__ = Mock(return_value=uow)
    uow.__exit__ = Mock(return_value=None)
    return uow


def _make_protocol(
    protocol_id: UUID,
    max_stored_distance: float = 100.0,
) -> model.Protocol:
    return model.Protocol(  # type: ignore[call-arg]
        id=protocol_id,
        code="SNP_HAMMING_TEST",
        name="SNP Hamming Test",
        is_integer_distance=True,
        protocol_type=enum.ProtocolType.SEQ_DISTANCE,
        seq_distance_type=enum.SeqDistanceType.SNP_HAMMING,
        ref_seq_id=uuid4(),
        max_stored_distance=max_stored_distance,
    )


def _make_seq_distance(
    *,
    protocol_id: UUID,
    profile_id: UUID,
    distances: dict[str, float],
) -> model.SeqDistance:
    return model.SeqDistance(  # type: ignore[call-arg]
        id=uuid4(),
        sample_id=uuid4(),
        protocol_id=protocol_id,
        seq_profile_id=profile_id,
        format=enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP,
        content=json.dumps(distances),
    )


class _RepositoryStub:
    def __init__(self, protocol: model.Protocol, distances: list[model.SeqDistance]):
        self.protocol = protocol
        self.distances = distances
        self.quality: dict[UUID, enum.QualityControlResult | None] = {}

    def filter_seq_profiles_by_quality(
        self,
        _uow: BaseUnitOfWork,
        seq_profile_ids: list[UUID],
        allowed_qc_results: set[enum.QualityControlResult],
    ) -> list[UUID]:
        """Return eligible IDs in reverse order to exercise label alignment."""
        return [
            profile_id
            for profile_id in reversed(seq_profile_ids)
            if self.quality.get(profile_id, enum.QualityControlResult.PASS)
            in allowed_qc_results
        ]

    def uow(self) -> Mock:
        return _mock_uow()

    def crud(
        self,
        _uow: Any,
        _user_id: UUID | None,
        model_class: type[Any],
        operation: CrudOperation,
        **_kwargs: Any,
    ) -> Any:
        if model_class is model.Protocol and operation == CrudOperation.READ_ONE:
            return self.protocol
        if model_class is model.SeqDistance and operation == CrudOperation.READ_ALL:
            return self.distances
        raise AssertionError(f"Unexpected crud call: {model_class} {operation}")


class _SeqServiceStub:
    def __init__(self, repository: _RepositoryStub):
        self.repository = repository

    def generate_id(self) -> UUID:
        return uuid4()


def _make_distance_rows(
    profile_ids: list[UUID],
    pairs: dict[tuple[int, int], float],
    *,
    reverse_order: bool = False,
    symmetric: bool = True,
) -> list[tuple[UUID, dict[str, float]]]:
    distance_maps: list[dict[str, float]] = [{} for _ in profile_ids]
    pair_items = list(pairs.items())
    if reverse_order:
        pair_items.reverse()
    for (left_index, right_index), distance in pair_items:
        distance_maps[left_index][str(profile_ids[right_index])] = distance
        if symmetric:
            distance_maps[right_index][str(profile_ids[left_index])] = distance

    profile_indexes = list(range(len(profile_ids)))
    if reverse_order:
        profile_indexes.reverse()
        distance_maps = [
            dict(reversed(list(distance_map.items()))) for distance_map in distance_maps
        ]
    return [(profile_ids[index], distance_maps[index]) for index in profile_indexes]


def _calculate_tree(
    profile_ids: list[UUID],
    distance_rows: list[tuple[UUID, dict[str, float]]],
    tree_algorithm: enum.TreeAlgorithm,
    *,
    max_stored_distance: float = 100.0,
    leaf_names: list[str] | None = None,
) -> model.PhylogeneticTree:
    protocol_id = uuid4()
    protocol = _make_protocol(protocol_id, max_stored_distance)
    distances = [
        _make_seq_distance(
            protocol_id=protocol_id,
            profile_id=profile_id,
            distances=distance_map,
        )
        for profile_id, distance_map in distance_rows
    ]
    service = _SeqServiceStub(_RepositoryStub(protocol, distances))
    cmd = command.CalculatePhylogeneticTreeCommand(
        protocol_id=protocol_id,
        tree_algorithm=tree_algorithm,
        seq_profile_ids=profile_ids,
        leaf_names=leaf_names,
    )
    return seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]


def _calculate_reference_newick(
    profile_ids: list[UUID],
    distance_rows: list[tuple[UUID, dict[str, float]]],
    tree_algorithm: enum.TreeAlgorithm,
    max_stored_distance: float,
    leaf_names: list[str] | None = None,
) -> str:
    protocol_id = uuid4()
    tree_leaf_names = leaf_names or [str(profile_id) for profile_id in profile_ids]
    distances = [
        _make_seq_distance(
            protocol_id=protocol_id,
            profile_id=profile_id,
            distances=distance_map,
        )
        for profile_id, distance_map in distance_rows
    ]
    # Exercise the dense reference path independently of sparse dispatch.
    # pylint: disable=protected-access
    reference_matrix, _, reference_leaf_names = (
        SparseTreeCalculator._build_condensed_distance_matrix(
            distances,
            profile_ids,
            tree_leaf_names,
            max_stored_distance,
        )
    )
    return SparseTreeCalculator._calculate_newick_repr(
        tree_algorithm,
        reference_matrix,
        reference_leaf_names,
    )


def _get_pairwise_newick_distances(newick_repr: str) -> dict[tuple[str, str], float]:
    tree = Phylo.read(StringIO(newick_repr), "newick")
    terminals = tree.get_terminals()
    distances = {}
    for left_index, left in enumerate(terminals):
        for right in terminals[left_index + 1 :]:
            first, second = sorted((str(left.name), str(right.name)))
            distances[first, second] = tree.distance(left, right)
    return distances


def _assert_equivalent_newick(first: str, second: str) -> None:
    first_distances = _get_pairwise_newick_distances(first)
    second_distances = _get_pairwise_newick_distances(second)
    assert first_distances.keys() == second_distances.keys()
    for pair, distance in first_distances.items():
        assert second_distances[pair] == pytest.approx(distance, abs=1e-6)


def test_calculated_tree_returns_only_leaves_with_distances() -> None:
    protocol_id = uuid4()
    included_profile_ids = [uuid4(), uuid4()]
    missing_profile_id = uuid4()
    protocol = _make_protocol(protocol_id)
    distances = [
        _make_seq_distance(
            protocol_id=protocol_id,
            profile_id=included_profile_ids[0],
            distances={str(included_profile_ids[1]): 3.0},
        ),
        _make_seq_distance(
            protocol_id=protocol_id,
            profile_id=included_profile_ids[1],
            distances={str(included_profile_ids[0]): 3.0},
        ),
    ]
    service = _SeqServiceStub(_RepositoryStub(protocol, distances))
    cmd = command.CalculatePhylogeneticTreeCommand(
        protocol_id=protocol_id,
        tree_algorithm=enum.TreeAlgorithm.SLINK,
        seq_profile_ids=[
            included_profile_ids[0],
            missing_profile_id,
            included_profile_ids[1],
        ],
        leaf_names=["included-a", "missing", "included-b"],
    )

    tree = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]

    assert tree.profile_ids == included_profile_ids
    assert tree.qc_excluded_profile_ids == []
    assert tree.leaf_names == ["included-a", "included-b"]
    assert "included-a" in tree.newick_repr
    assert "included-b" in tree.newick_repr
    assert "missing" not in tree.newick_repr


@pytest.mark.parametrize(
    "algorithm",
    [enum.TreeAlgorithm.SLINK, enum.TreeAlgorithm.UPGMA, enum.TreeAlgorithm.NJ],
)
def test_quality_filter_removes_bridge_before_partitioning(
    algorithm: enum.TreeAlgorithm,
) -> None:
    """An excluded profile must not connect two otherwise isolated leaves."""
    ids = [uuid4() for _ in range(3)]
    protocol_id = uuid4()
    rows = _make_distance_rows(ids, {(0, 1): 1.0, (1, 2): 1.0})
    repository = _RepositoryStub(
        _make_protocol(protocol_id, 10.0),
        [
            _make_seq_distance(protocol_id=protocol_id, profile_id=key, distances=row)
            for key, row in rows
        ],
    )
    repository.quality = {
        ids[1]: enum.QualityControlResult.FAIL,
        ids[2]: enum.QualityControlResult.WARN,
    }
    service = _SeqServiceStub(repository)
    cmd = command.CalculatePhylogeneticTreeCommand(
        protocol_id=protocol_id,
        tree_algorithm=algorithm,
        seq_profile_ids=ids,
        leaf_names=["A", "bridge", "C"],
    )
    tree = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]
    assert tree.profile_ids == [ids[0], ids[2]]
    assert tree.qc_excluded_profile_ids == [ids[1]]
    assert tree.leaf_names == ["A", "C"]
    assert _get_pairwise_newick_distances(tree.newick_repr) == {("A", "C"): 20.0}

    cmd.allowed_qc_results = {enum.QualityControlResult.FAIL}
    only = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]
    assert only.profile_ids == [ids[1]]
    assert only.qc_excluded_profile_ids == [ids[0], ids[2]]
    assert only.newick_repr == "(bridge);"
    cmd.allowed_qc_results = set()
    empty = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]
    assert empty.profile_ids == empty.leaf_names == []
    assert empty.qc_excluded_profile_ids == ids
    assert empty.newick_repr == "();"

    cmd.seq_profile_ids = [ids[1]]
    cmd.leaf_names = ["bridge"]
    singleton = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]
    assert singleton.newick_repr == "();"
    assert singleton.qc_excluded_profile_ids == [ids[1]]

    repository.quality[ids[1]] = None
    unknown = seq_service_calculate_phylogenetic_tree(service, cmd)  # type: ignore[arg-type]
    assert unknown.qc_excluded_profile_ids == []


def test_sparse_slink_preserves_zero_and_tied_cycle_heights() -> None:
    """Ties and zero-weight edges must not depend on map order."""
    ids = [uuid4() for _ in range(5)]
    pairs = {(0, 2): 0.0, (0, 1): 2.0, (1, 2): 2.0, (1, 3): 1.0, (2, 3): 3.0}
    rows = _make_distance_rows(ids, pairs)
    algorithm = enum.TreeAlgorithm.SLINK
    reference = _calculate_reference_newick(ids, rows, algorithm, 100.0)
    tree = _calculate_tree(ids, rows, algorithm)
    _assert_equivalent_newick(tree.newick_repr, reference)
    reordered = [(key, dict(reversed(row.items()))) for key, row in reversed(rows)]
    assert _calculate_tree(ids, reordered, algorithm).newick_repr == tree.newick_repr


def test_deep_slink_uses_no_dense_matrix_or_recursion_limit_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A single chain can exceed the interpreter's recursion limit."""
    count = sys.getrecursionlimit() + 10
    ids = [uuid4() for _ in range(count)]
    rows = _make_distance_rows(ids, {(i, i + 1): 1.0 for i in range(count - 1)})
    for name in (
        "_build_condensed_distance_matrix",
        "_build_component_condensed_distance_matrix",
    ):
        monkeypatch.setattr(
            SparseTreeCalculator,
            name,
            Mock(side_effect=AssertionError),
        )
    with monkeypatch.context() as scoped:
        scoped.setattr(sys, "setrecursionlimit", Mock(side_effect=AssertionError))
        tree = _calculate_tree(ids, rows, enum.TreeAlgorithm.SLINK)
    assert tree.newick_repr.count("(") == tree.newick_repr.count(")") == count - 1
    assert tree.newick_repr.count(":1.00") == count


def test_iterative_nj_preserves_quoting_precision_and_deep_branches() -> None:
    """Match Biopython on shallow input and preserve all deeper branches."""
    # Inject a skewed clade directly without running quadratic matrix construction.
    # pylint: disable=protected-access
    root = Clade(
        clades=[
            Clade(name="A, B", branch_length=1 / 3),
            Clade(name="C's", branch_length=0),
        ]
    )
    assert SparseTreeCalculator._write_nj_newick(root) == Tree(root).format("newick")
    for _ in range(sys.getrecursionlimit() + 1):
        root.branch_length = 1.0
        root = Clade(clades=[root, Clade(name="D", branch_length=1.0)])
    assert SparseTreeCalculator._correct_nj_subtree_and_get_depth(
        root
    ) == pytest.approx(sys.getrecursionlimit() + 1 + 1 / 3)
    assert (
        SparseTreeCalculator._write_nj_newick(root).count(",D:1")
        == sys.getrecursionlimit() + 1
    )


@pytest.mark.parametrize(
    ("tree_algorithm", "expected_ac_distance"),
    [
        (enum.TreeAlgorithm.SLINK, 2.0),
        (enum.TreeAlgorithm.UPGMA, 6.0),
    ],
    ids=["single-linkage", "average-linkage"],
)
def test_split_linkage_preserves_distances_for_interleaved_components(
    tree_algorithm: enum.TreeAlgorithm,
    expected_ac_distance: float,
) -> None:
    """Preserve pairwise heights when component members alternate in the request."""
    profile_ids = [uuid4() for _ in range(6)]
    pairs = {
        (0, 2): 1.0,
        (2, 4): 2.0,
        (0, 4): 10.0,
        (1, 3): 3.0,
        (1, 4): 15.0,
    }
    distance_rows = _make_distance_rows(profile_ids[:5], pairs)
    leaf_names = ["A", "E", "B", "F", "C", "omitted"]
    reference_newick = _calculate_reference_newick(
        profile_ids,
        distance_rows,
        tree_algorithm,
        10.0,
        leaf_names,
    )

    tree = _calculate_tree(
        profile_ids,
        distance_rows,
        tree_algorithm,
        max_stored_distance=10.0,
        leaf_names=leaf_names,
    )
    repeated_tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(profile_ids[:5], pairs, reverse_order=True),
        tree_algorithm,
        max_stored_distance=10.0,
        leaf_names=leaf_names,
    )

    assert tree.profile_ids == profile_ids[:5]
    assert tree.leaf_names == leaf_names[:5]
    assert tree.newick_repr == repeated_tree.newick_repr
    _assert_equivalent_newick(tree.newick_repr, reference_newick)
    pairwise_distances = _get_pairwise_newick_distances(tree.newick_repr)
    assert pairwise_distances[("A", "B")] == pytest.approx(2.0)
    assert pairwise_distances[("A", "C")] == pytest.approx(2.0 * expected_ac_distance)
    assert pairwise_distances[("E", "F")] == pytest.approx(6.0)
    assert pairwise_distances[("A", "E")] == pytest.approx(20.0)
    assert "omitted" not in tree.newick_repr


def test_one_sided_zero_distance_connects_profiles_below_the_cap() -> None:
    """Treat a one-sided zero as an edge rather than a missing value."""
    profile_ids = [uuid4() for _ in range(3)]
    tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(
            profile_ids,
            {(0, 1): 0.0},
            symmetric=False,
        ),
        enum.TreeAlgorithm.SLINK,
        max_stored_distance=5.0,
        leaf_names=["A", "B", "C"],
    )

    pairwise_distances = _get_pairwise_newick_distances(tree.newick_repr)
    assert pairwise_distances[("A", "B")] == pytest.approx(0.0)
    assert pairwise_distances[("A", "C")] == pytest.approx(10.0)
    assert pairwise_distances[("B", "C")] == pytest.approx(10.0)


def test_average_linkage_preserves_near_cap_merge_heights() -> None:
    """Keep average-linkage merges just below the storage cap."""
    profile_ids = [uuid4() for _ in range(4)]
    max_stored_distance = 1e16
    pairs = {
        (0, 1): max_stored_distance - 2.0,
        (1, 2): max_stored_distance - 2.0,
    }
    distance_rows = _make_distance_rows(profile_ids, pairs)
    leaf_names = ["A", "B", "C", "D"]

    tree = _calculate_tree(
        profile_ids,
        distance_rows,
        enum.TreeAlgorithm.UPGMA,
        max_stored_distance=max_stored_distance,
        leaf_names=leaf_names,
    )
    repeated_tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(profile_ids, pairs, reverse_order=True),
        enum.TreeAlgorithm.UPGMA,
        max_stored_distance=max_stored_distance,
        leaf_names=leaf_names,
    )
    reference_newick = _calculate_reference_newick(
        profile_ids,
        distance_rows,
        enum.TreeAlgorithm.UPGMA,
        max_stored_distance,
        leaf_names,
    )

    assert tree.newick_repr == repeated_tree.newick_repr
    _assert_equivalent_newick(tree.newick_repr, reference_newick)


def test_conflicting_directional_distances_follow_requested_profile_order() -> None:
    """Resolve conflicting rows by request order, not repository order."""
    first_id = uuid4()
    second_id = uuid4()
    rows = [
        (first_id, {str(second_id): 1.0}),
        (second_id, {str(first_id): 3.0}),
    ]

    forward_tree = _calculate_tree(
        [first_id, second_id],
        rows,
        enum.TreeAlgorithm.SLINK,
        max_stored_distance=5.0,
        leaf_names=["A", "B"],
    )
    reverse_tree = _calculate_tree(
        [second_id, first_id],
        rows,
        enum.TreeAlgorithm.SLINK,
        max_stored_distance=5.0,
        leaf_names=["B", "A"],
    )

    assert _get_pairwise_newick_distances(forward_tree.newick_repr)[
        ("A", "B")
    ] == pytest.approx(6.0)
    assert _get_pairwise_newick_distances(reverse_tree.newick_repr)[
        ("A", "B")
    ] == pytest.approx(2.0)


@pytest.mark.parametrize(
    "tree_algorithm",
    [enum.TreeAlgorithm.SLINK, enum.TreeAlgorithm.UPGMA, enum.TreeAlgorithm.NJ],
)
def test_profiles_with_only_maximum_distances_remain_in_tree(
    tree_algorithm: enum.TreeAlgorithm,
) -> None:
    """Keep isolated profiles with stored but empty distance maps."""
    profile_ids = [uuid4() for _ in range(4)]
    distance_rows = _make_distance_rows(profile_ids, {})
    tree = _calculate_tree(
        profile_ids,
        distance_rows,
        tree_algorithm,
        max_stored_distance=7.0,
        leaf_names=["A", "B", "C", "D"],
    )
    reference_newick = _calculate_reference_newick(
        profile_ids,
        distance_rows,
        tree_algorithm,
        7.0,
        ["A", "B", "C", "D"],
    )

    assert tree.profile_ids == profile_ids
    assert tree.leaf_names == ["A", "B", "C", "D"]
    if tree_algorithm != enum.TreeAlgorithm.NJ:
        _assert_equivalent_newick(tree.newick_repr, reference_newick)
    assert set(_get_pairwise_newick_distances(tree.newick_repr).values()) == {14.0}


def test_two_isolated_nj_leaves_each_reach_the_cap() -> None:
    """Attach both isolated leaves at the full cap."""
    profile_ids = [uuid4(), uuid4()]
    tree = _calculate_tree(
        profile_ids,
        [(profile_ids[0], {}), (profile_ids[1], {})],
        enum.TreeAlgorithm.NJ,
        max_stored_distance=8.0,
        leaf_names=["A", "B"],
    )

    assert _get_pairwise_newick_distances(tree.newick_repr)[
        ("A", "B")
    ] == pytest.approx(16.0)


@pytest.mark.parametrize(
    "tree_algorithm",
    [enum.TreeAlgorithm.SLINK, enum.TreeAlgorithm.UPGMA, enum.TreeAlgorithm.NJ],
)
def test_component_trees_keep_default_profile_names(
    tree_algorithm: enum.TreeAlgorithm,
) -> None:
    """Use profile UUIDs as labels when no custom names are supplied."""
    profile_ids = [uuid4() for _ in range(3)]
    tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(profile_ids, {(0, 1): 2.0}),
        tree_algorithm,
        max_stored_distance=10.0,
    )
    expected_names = [str(profile_id) for profile_id in profile_ids]

    assert tree.leaf_names == expected_names
    assert all(leaf_name in tree.newick_repr for leaf_name in expected_names)


def test_multiple_component_nj_aligns_deepest_leaves_at_the_cap() -> None:
    """Align maximum depths without altering within-component distances."""
    profile_ids = [uuid4() for _ in range(6)]
    leaf_names = ["A", "B", "C", "D", "E", "F"]
    pairs = {
        (0, 1): 6.0,
        (0, 2): 6.0,
        (0, 3): 3.0,
        (1, 2): 9.0,
        (1, 3): 8.0,
        (2, 3): 5.0,
        (4, 5): 2.0,
    }
    distance_rows = _make_distance_rows(profile_ids, pairs)
    tree = _calculate_tree(
        profile_ids,
        distance_rows,
        enum.TreeAlgorithm.NJ,
        max_stored_distance=10.0,
        leaf_names=leaf_names,
    )
    repeated_tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(profile_ids, pairs, reverse_order=True),
        enum.TreeAlgorithm.NJ,
        max_stored_distance=10.0,
        leaf_names=leaf_names,
    )
    assert tree.newick_repr == repeated_tree.newick_repr
    pairwise_distances = _get_pairwise_newick_distances(tree.newick_repr)
    assert set(pairwise_distances) == {
        tuple(sorted((left, right)))
        for index, left in enumerate(leaf_names)
        for right in leaf_names[index + 1 :]
    }

    parsed_tree = Phylo.read(StringIO(tree.newick_repr), "newick")
    component_roots = parsed_tree.root.clades
    component_leaves = {
        frozenset(str(clade.name) for clade in root.get_terminals()): root
        for root in component_roots
    }
    assert set(component_leaves) == {
        frozenset(leaf_names[:4]),
        frozenset(leaf_names[4:]),
    }
    for root in component_roots:
        depths = [parsed_tree.distance(leaf) for leaf in root.get_terminals()]
        assert max(depths) == pytest.approx(10.0)
    assert component_leaves[frozenset(["E", "F"])].branch_length == pytest.approx(9.0)

    _assert_local_nj_distances(profile_ids, leaf_names, pairs, pairwise_distances)


def _assert_local_nj_distances(
    profile_ids: list[UUID],
    leaf_names: list[str],
    pairs: dict[tuple[int, int], float],
    pairwise_distances: dict[tuple[str, str], float],
) -> None:
    """Compare each subtree with NJ on its own distance matrix."""
    for component in ((0, 1, 2, 3), (4, 5)):
        component_index = {
            profile_index: local_index
            for local_index, profile_index in enumerate(component)
        }
        component_profile_ids = [profile_ids[index] for index in component]
        component_leaf_names = [leaf_names[index] for index in component]
        component_pairs = {
            (component_index[left], component_index[right]): distance
            for (left, right), distance in pairs.items()
            if left in component_index and right in component_index
        }
        component_rows = _make_distance_rows(
            component_profile_ids,
            component_pairs,
        )
        component_reference = _calculate_reference_newick(
            component_profile_ids,
            component_rows,
            enum.TreeAlgorithm.NJ,
            10.0,
            component_leaf_names,
        )
        for pair, distance in _get_pairwise_newick_distances(
            component_reference
        ).items():
            assert pairwise_distances[pair] == pytest.approx(distance, abs=1e-5)


def test_nj_preserves_negative_connector_for_overdepth_component() -> None:
    """Local correction gives B a depth of 11, so its connector must be -1."""
    ids = [uuid4() for _ in range(5)]
    pairs = {(0, 2): 1.0, (0, 3): 1.0, (1, 2): 1.0, (1, 3): 8.0, (2, 3): 5.0}
    tree = _calculate_tree(
        ids,
        _make_distance_rows(ids, pairs),
        enum.TreeAlgorithm.NJ,
        max_stored_distance=10.0,
        leaf_names=list("ABCDE"),
    )
    parsed = Phylo.read(StringIO(tree.newick_repr), "newick")
    subtree, singleton = parsed.root.clades
    assert subtree.branch_length == -1.0
    assert singleton.branch_length == 10.0
    assert subtree.distance("B") == 11.0
    assert parsed.distance("B") == 10.0
    assert max(parsed.distance(leaf) for leaf in parsed.get_terminals()) == 10.0


def test_neighbor_joining_component_corrects_negative_branch_lengths() -> None:
    """Correct negative local NJ limbs before calculating connector lengths."""
    profile_ids = [uuid4() for _ in range(5)]
    pairs = {
        (0, 1): 9.2,
        (0, 2): 9.8,
        (1, 2): 3.8,
        (0, 3): 5.9,
        (1, 3): 1.3,
        (2, 3): 1.5,
    }
    tree = _calculate_tree(
        profile_ids,
        _make_distance_rows(profile_ids, pairs),
        enum.TreeAlgorithm.NJ,
        max_stored_distance=20.0,
        leaf_names=["A", "B", "C", "D", "E"],
    )
    parsed_tree = Phylo.read(StringIO(tree.newick_repr), "newick")
    branch_lengths = [
        clade.branch_length
        for clade in parsed_tree.find_clades()
        if clade is not parsed_tree.root and clade.branch_length is not None
    ]

    assert all(branch_length >= 0.0 for branch_length in branch_lengths)
    for root in parsed_tree.root.clades:
        assert max(
            parsed_tree.distance(x) for x in root.get_terminals()
        ) == pytest.approx(20.0)


def test_non_finite_distance_uses_the_existing_dense_fallback() -> None:
    """Preserve dense calculation behavior for non-finite input."""
    profile_ids = [uuid4(), uuid4()]
    distance_rows = [
        (profile_ids[0], {str(profile_ids[1]): float("nan")}),
        (profile_ids[1], {}),
    ]

    with pytest.raises(ValueError):
        _calculate_tree(
            profile_ids,
            distance_rows,
            enum.TreeAlgorithm.SLINK,
            max_stored_distance=10.0,
        )


@pytest.mark.parametrize(
    "tree_algorithm",
    [enum.TreeAlgorithm.SLINK, enum.TreeAlgorithm.UPGMA, enum.TreeAlgorithm.NJ],
)
def test_single_component_keeps_the_full_matrix_result(
    tree_algorithm: enum.TreeAlgorithm,
) -> None:
    """Compare a connected input with the unsplit matrix calculation."""
    profile_ids = [uuid4() for _ in range(3)]
    leaf_names = ["A", "B", "C"]
    distance_rows = _make_distance_rows(
        profile_ids,
        {(0, 1): 1.0, (0, 2): 3.0, (1, 2): 2.0},
    )
    tree = _calculate_tree(
        profile_ids,
        distance_rows,
        tree_algorithm,
        max_stored_distance=10.0,
        leaf_names=leaf_names,
    )
    reference_newick = _calculate_reference_newick(
        profile_ids,
        distance_rows,
        tree_algorithm,
        10.0,
        leaf_names,
    )

    assert tree.newick_repr == reference_newick


def test_empty_and_single_profile_tree_results_are_unchanged() -> None:
    """Keep the empty and singleton Newick conventions for sparse input."""
    empty_tree = _calculate_tree(
        [],
        [],
        enum.TreeAlgorithm.SLINK,
        leaf_names=[],
    )
    single_profile_id = uuid4()
    single_tree = _calculate_tree(
        [single_profile_id],
        [],
        enum.TreeAlgorithm.SLINK,
        leaf_names=["only"],
    )
    no_rows_tree = _calculate_tree(
        [uuid4(), uuid4()],
        [],
        enum.TreeAlgorithm.SLINK,
    )

    assert empty_tree.newick_repr == "();"
    assert single_tree.newick_repr == "(only);"
    assert no_rows_tree.newick_repr == "();"
    assert no_rows_tree.profile_ids == []


def test_unsupported_distance_based_tree_algorithm_keeps_error_path() -> None:
    """Reject a distance algorithm that has no implementation."""
    profile_ids = [uuid4(), uuid4()]
    with pytest.raises(
        InvalidArgumentsError, match="tree algorithm not yet implemented"
    ):
        _calculate_tree(
            profile_ids,
            _make_distance_rows(profile_ids, {(0, 1): 1.0}),
            enum.TreeAlgorithm.CLINK,
        )
