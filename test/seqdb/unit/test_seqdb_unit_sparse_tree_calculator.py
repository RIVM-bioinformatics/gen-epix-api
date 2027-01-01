"""Exercise the public in-memory calculation and Newick cut contracts."""

import sys
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.seqdb.domain import enum, exc, model
from gen_epix.seqdb.sparse_tree_calculator import SparseTreeCalculator

# Ruff groups the repository's test package with first-party imports.
# pylint: disable-next=wrong-import-order
from test.seqdb.unit.services.seq.test_seqdb_unit_services_seq_calculate_phylogenetic_tree import (
    _make_seq_distance,
)


def test_calculate_identity_and_selection() -> None:
    """Preserve supplied IDs and generate UUID4s independently of profile selection."""
    protocol_id = uuid4()
    first, rejected, last = [uuid4() for _ in range(3)]
    rows = tuple(
        _make_seq_distance(
            protocol_id=protocol_id, profile_id=profile_id, distances={str(rejected): 1}
        )
        for profile_id in (first, last)
    )
    tree = SparseTreeCalculator.calculate(
        tree_algorithm=enum.TreeAlgorithm.SLINK,
        leaf_names=["one,1", "four"],
        max_stored_distance=10,
        seq_distances=rows,
        qc_excluded_profile_ids={rejected},
    )
    assert isinstance(tree.id, UUID) and tree.id.version == 4
    assert tree.protocol_id == NULL_ID
    assert tree.profile_ids == [first, last]
    assert tree.qc_excluded_profile_ids == [rejected]
    assert tree.leaf_names == ["one,1", "four"]
    assert sorted(SparseTreeCalculator.cut_newick(tree.newick_repr, height=1)) == [
        "('one,1');",
        "(four);",
    ]

    supplied = UUID(int=0)
    empty = SparseTreeCalculator.calculate(
        tree_algorithm=enum.TreeAlgorithm.SLINK,
        max_stored_distance=10,
        seq_distances=(),
        qc_excluded_profile_ids={rejected},
        tree_id=supplied,
    )
    assert empty.id == supplied
    assert empty.newick_repr == "();"


@pytest.mark.parametrize("singleton", [True, False])
def test_flagged_source_overrides_eligibility(singleton: bool) -> None:
    """Combine row flags with explicit exclusions before selecting leaves."""
    protocol_id, flagged, retained, explicit = [uuid4() for _ in range(4)]
    source_ids = [flagged] if singleton else [flagged, retained, explicit]
    rows = [
        model.FilteredSeqDistance.model_validate(
            {
                **_make_seq_distance(
                    protocol_id=protocol_id, profile_id=profile_id, distances={}
                ).model_dump(),
                "is_qc_excluded": profile_id == flagged,
            }
        )
        for profile_id in source_ids
    ]
    excluded = None if singleton else {explicit}
    tree = SparseTreeCalculator.calculate(
        tree_algorithm=enum.TreeAlgorithm.SLINK,
        leaf_names=["bad"] if singleton else ["bad", "good", "excluded"],
        max_stored_distance=10,
        seq_distances=rows,
        qc_excluded_profile_ids=excluded,
    )
    assert tree.profile_ids == ([] if singleton else [retained])
    assert tree.newick_repr == ("();" if singleton else "(good);")
    assert tree.qc_excluded_profile_ids == (
        [flagged] if singleton else [flagged, explicit]
    )
    assert excluded is None or flagged not in excluded


@pytest.mark.parametrize("problem", ["duplicate", "mixed", "protocol"])
def test_inconsistent_selection(problem: str) -> None:
    """Reject duplicate sources or inconsistent protocols."""
    profile_id, protocol_id = uuid4(), uuid4()
    with pytest.raises(exc.InvalidArgumentsError):
        SparseTreeCalculator.calculate(
            tree_algorithm=enum.TreeAlgorithm.NJ,
            protocol_id=uuid4() if problem == "protocol" else NULL_ID,
            max_stored_distance=10,
            seq_distances=[
                _make_seq_distance(
                    protocol_id=protocol_id, profile_id=profile_id, distances={}
                ),
                _make_seq_distance(
                    protocol_id=uuid4() if problem == "mixed" else protocol_id,
                    profile_id=profile_id if problem == "duplicate" else uuid4(),
                    distances={},
                ),
            ],
        )


def test_leaf_names_match_rows_before_qc() -> None:
    """Require labels even for rows later excluded by QC."""
    source = uuid4()
    with pytest.raises(ValueError, match="leaf_names"):
        SparseTreeCalculator.calculate(
            tree_algorithm=enum.TreeAlgorithm.SLINK,
            max_stored_distance=10,
            seq_distances=[model.BasicSeqDistance(id=source, distances={})],
            qc_excluded_profile_ids={source},
            leaf_names=[],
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
