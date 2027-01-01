"""Exercise the public in-memory calculation and Newick cut contracts."""

import sys
from uuid import UUID, uuid4

import pytest

from gen_epix.seqdb.domain import command, enum, exc
from gen_epix.seqdb.sparse_tree_calculator import SparseTreeCalculator

# Ruff groups the repository's test package with first-party imports.
# pylint: disable-next=wrong-import-order
from test.seqdb.unit.services.seq.test_seqdb_unit_services_seq_calculate_phylogenetic_tree import (
    _make_protocol,
    _make_seq_distance,
)


def test_calculate_identity_and_selection() -> None:
    """Preserve supplied IDs and generate UUID4s independently of profile selection."""
    protocol_id = uuid4()
    first, rejected, unknown, last = [uuid4() for _ in range(4)]
    cmd = command.CalculatePhylogeneticTreeCommand(
        protocol_id=protocol_id,
        tree_algorithm=enum.TreeAlgorithm.SLINK,
        seq_profile_ids=[first, rejected, unknown, last],
        leaf_names=["one,1", "excluded", "unknown", "four"],
    )
    rows = tuple(
        _make_seq_distance(
            protocol_id=protocol_id, profile_id=profile_id, distances={str(rejected): 1}
        )
        for profile_id in (last, first)
    )
    protocol = _make_protocol(protocol_id, 10)
    tree = SparseTreeCalculator.calculate(
        cmd,
        protocol=protocol,
        distances=rows,
        eligible_profile_ids={last, first},
        qc_excluded_profile_ids={rejected},
    )
    assert isinstance(tree.id, UUID) and tree.id.version == 4
    assert tree.profile_ids == [first, last]
    assert tree.qc_excluded_profile_ids == [rejected]
    assert tree.leaf_names == ["one,1", "four"]
    assert sorted(SparseTreeCalculator.cut_newick(tree.newick_repr, height=1)) == [
        "('one,1');",
        "(four);",
    ]

    supplied = UUID(int=0)
    empty = SparseTreeCalculator.calculate(
        cmd,
        protocol=protocol,
        distances=(),
        eligible_profile_ids={first},
        qc_excluded_profile_ids={rejected},
        tree_id=supplied,
    )
    assert empty.id == supplied
    assert empty.newick_repr == "();"


@pytest.mark.parametrize("problem", ["duplicate", "overlap", "extra", "protocol"])
def test_inconsistent_selection(problem: str) -> None:
    """Reject conflicting profile sets and protocol mismatches before calculation."""
    profile_id, protocol_id = uuid4(), uuid4()
    cmd = command.CalculatePhylogeneticTreeCommand(
        protocol_id=protocol_id,
        tree_algorithm=enum.TreeAlgorithm.NJ,
        seq_profile_ids=[profile_id] * (2 if problem == "duplicate" else 1),
    )
    excluded = {"overlap": {profile_id}, "extra": {uuid4()}}.get(problem, set())
    with pytest.raises(exc.InvalidArgumentsError):
        SparseTreeCalculator.calculate(
            cmd,
            protocol=_make_protocol(uuid4() if problem == "protocol" else protocol_id),
            distances=[],
            eligible_profile_ids={profile_id},
            qc_excluded_profile_ids=excluded,
        )


@pytest.mark.parametrize(
    ("text", "height", "expected"),
    [
        ("();", 0, []),
        ("('A,B');", 0, ["('A,B');"]),
        ("((A:2,B:2):8,(C:5,D:5):5);", 2, ["(A:2,B:2);", "(C);", "(D);"]),
        ("((A:11,B:1)Inner:-1,E:10):0;\n", 10, ["((A:11,B:1)Inner:-1,E:10);"]),
        ("((A:11,B:1)Inner:-1,E:10);", 9, ["(A);", "(B);", "(E);"]),
        (
            "(('A,B':0,'O''Neil':0)'node 1':2,C:1e1,D:1);",
            0,
            ["('A,B':0,'O''Neil':0)'node 1';", "(C);", "(D);"],
        ),
        ("((A:0.1,B:0):0.2,C:0.3);", 0.3, ["((A:0.1,B:0):0.2,C:0.3);"]),
    ],
)
def test_cut_newick(text: str, height: float, expected: list[str]) -> None:
    """Cut inclusively while preserving labels, signed edges and child order."""
    assert SparseTreeCalculator.cut_newick(text, height=height) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "();();",
        "(A,B:1);",
        "(A:1,);",
        "(A:1",
        "(A:1,B:1)",
        "('bad:1);",
        "(A:1e999);",
        "(A:nan);",
    ],
)
def test_invalid_newick(text: str) -> None:
    """Reject malformed trees rather than returning a partial forest."""
    with pytest.raises(ValueError):
        SparseTreeCalculator.cut_newick(text, height=0)


@pytest.mark.parametrize("height", [-1, float("nan"), float("inf")])
def test_invalid_height(height: float) -> None:
    """Validate the cutoff even when there are no leaves."""
    with pytest.raises(ValueError):
        SparseTreeCalculator.cut_newick("();", height=height)


def test_deep_cut() -> None:
    """Cut a skewed tree deeper than the interpreter recursion limit."""
    depth = sys.getrecursionlimit() + 100
    text = "(" * depth + "A:1" + ",B:1):1" * (depth - 1) + ",B:1);"
    assert (
        SparseTreeCalculator.cut_newick(text, height=0) == ["(A);"] + ["(B);"] * depth
    )
