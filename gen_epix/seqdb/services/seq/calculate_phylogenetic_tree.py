"""Implement seqdb sequence service behavior for services.seq.calculate_phylogenetic_tree."""

import json
import math
import sys
from dataclasses import dataclass
from typing import Any, cast
from uuid import UUID

import numpy as np
import scipy  # type: ignore[import-untyped]
from Bio.Phylo.BaseTree import Clade  # type: ignore[import-untyped]
from Bio.Phylo.BaseTree import Tree as BioTree
from Bio.Phylo.TreeConstruction import DistanceMatrix, DistanceTreeConstructor  # type: ignore[import-untyped]
from scipy.cluster.hierarchy import ClusterNode  # type: ignore[import-untyped]

from gen_epix.commondb.domain import exc
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.repository.seq import BaseSeqRepository
from gen_epix.seqdb.domain.service.seq import BaseSeqService
from gen_epix.seqdb.services.seq.retrieve_seq_distances_by_seq_profiles import (
    seq_service_retrieve_seq_distances_by_seq_profiles,
)


@dataclass(slots=True)
class _TreeDistanceData:
    """Represents sparse distances and connected profile groups for one tree."""

    profile_ids: list[UUID]
    leaf_names: list[str]
    max_stored_distance: float
    distances: list[dict[int, float]]
    components: list[list[int]]
    requires_dense_fallback: bool


def _get_condensed_distance_matrix_index(i: int, j: int, n: int) -> int:
    """Return the condensed matrix offset for one unordered profile pair."""
    if i < j:
        i, j = j, i
    return n * j - j * (j + 1) // 2 + i - 1 - j


def _build_tree_distance_data(
    seq_distances: list[model.SeqDistance],
    seq_profile_ids: list[UUID],
    leaf_names: list[str],
    max_stored_distance: float,
) -> _TreeDistanceData:
    """Collect capped distances and partition profiles without a dense matrix.

    Args:
        seq_distances: Distance rows returned for the requested profiles.
        seq_profile_ids: Requested profile IDs in tree order.
        leaf_names: Names that correspond to the requested profile IDs.
        max_stored_distance: Value assigned to missing or capped distances.

    Returns:
        Sparse distances, the retained profile metadata, and ordered
        connected components.

    Raises:
        InvalidArgumentsError: A distance row uses an unsupported format.
        json.JSONDecodeError: A distance row does not contain valid JSON.
    """
    seq_distance_map = {distance.seq_profile_id: distance for distance in seq_distances}
    tree_seq_distances = [
        seq_distance_map[profile_id]
        for profile_id in seq_profile_ids
        if profile_id in seq_distance_map
    ]
    tree_profile_ids = [distance.seq_profile_id for distance in tree_seq_distances]
    tree_leaf_names = [
        name
        for name, profile_id in zip(leaf_names, seq_profile_ids)
        if profile_id in seq_distance_map
    ]
    tree_profile_id_idx_map = {
        str(profile_id): index for index, profile_id in enumerate(tree_profile_ids)
    }
    distances_by_profile: list[dict[int, float]] = [{} for _ in tree_profile_ids]
    non_finite_pairs: set[tuple[int, int]] = set()

    # Only below-cap pairs are stored, and each pair forms one undirected edge.
    for source_index, seq_distance in enumerate(tree_seq_distances):
        if seq_distance.format != enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP:
            raise exc.InvalidArgumentsError(
                "6c579865",
                f"Distance format {seq_distance.format.name} is not supported",
            )
        distance_map = json.loads(seq_distance.content)
        for target_id, distance in distance_map.items():
            target_index = tree_profile_id_idx_map.get(target_id)
            if target_index is None or source_index == target_index:
                continue

            pair = (min(source_index, target_index), max(source_index, target_index))
            capped_distance = min(distance, max_stored_distance)
            # Keep non-finite pairs for the dense fallback instead of splitting them.
            if not math.isfinite(float(capped_distance)):
                # Mark this pair as non-finite to trigger the dense fallback.
                non_finite_pairs.add(pair)
                distances_by_profile[source_index].pop(target_index, None)
                distances_by_profile[target_index].pop(source_index, None)
                continue

            # Update the non-finite pairs set and store the capped distance if below the max.
            non_finite_pairs.discard(pair)
            if capped_distance < max_stored_distance:
                value = float(capped_distance)
                distances_by_profile[source_index][target_index] = value
                distances_by_profile[target_index][source_index] = value
            else:
                distances_by_profile[source_index].pop(target_index, None)
                distances_by_profile[target_index].pop(source_index, None)

    # Identify connected components in the sparse distance graph.
    components = _find_distance_components(
        distances_by_profile,
        len(tree_profile_ids),
    )
    return _TreeDistanceData(
        profile_ids=tree_profile_ids,
        leaf_names=tree_leaf_names,
        max_stored_distance=max_stored_distance,
        distances=distances_by_profile,
        components=components,
        requires_dense_fallback=(
            bool(non_finite_pairs) or not math.isfinite(max_stored_distance)
        ),
    )


def _find_distance_components(
    distances_by_profile: list[dict[int, float]],
    n_profiles: int,
) -> list[list[int]]:
    """Find ordered connected components in the sparse distance graph."""
    parent = list(range(n_profiles))
    # Visit each undirected edge once before unioning its profile indices.
    for source_index, distance_map in enumerate(distances_by_profile):
        for target_index in distance_map:
            if source_index >= target_index:
                continue
            source_root = _find_component_root(parent, source_index)
            target_root = _find_component_root(parent, target_index)
            if source_root != target_root:
                parent[max(source_root, target_root)] = min(source_root, target_root)

    # Compress paths for all profile indices to ensure accurate component roots.
    components_by_root: dict[int, list[int]] = {}
    for profile_index in range(n_profiles):
        root = _find_component_root(parent, profile_index)
        components_by_root.setdefault(root, []).append(profile_index)
    return sorted(components_by_root.values(), key=lambda component: component[0])


def _find_component_root(parent: list[int], profile_index: int) -> int:
    """Find and compress one profile's disjoint-set root."""
    while parent[profile_index] != profile_index:
        parent[profile_index] = parent[parent[profile_index]]
        profile_index = parent[profile_index]
    return profile_index


def _build_condensed_distance_matrix(
    seq_distances: list[model.SeqDistance],
    seq_profile_ids: list[UUID],
    leaf_names: list[str],
    max_stored_distance: float,
) -> tuple[np.ndarray, list[UUID], list[str]]:
    """Build the condensed matrix for profiles that have stored distances."""
    seq_distance_map = {distance.seq_profile_id: distance for distance in seq_distances}
    tree_seq_distances = [
        seq_distance_map[profile_id]
        for profile_id in seq_profile_ids
        if profile_id in seq_distance_map
    ]
    tree_leaf_names = [
        name
        for name, profile_id in zip(leaf_names, seq_profile_ids)
        if profile_id in seq_distance_map
    ]
    tree_profile_ids = [distance.seq_profile_id for distance in tree_seq_distances]
    tree_profile_id_idx_map = {
        str(profile_id): index for index, profile_id in enumerate(tree_profile_ids)
    }

    # Initialize the disjoint-set parent array for connected component detection.
    n_seqs_with_distances = len(tree_profile_ids)
    condensed_distance_matrix = max_stored_distance * np.ones(
        (int(n_seqs_with_distances * (n_seqs_with_distances - 1) / 2),),
        dtype=float,
    )

    # Populate the condensed distance matrix with the capped distances.
    for i, seq_distance in enumerate(tree_seq_distances):
        if seq_distance.format != enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP:
            raise exc.InvalidArgumentsError(
                "6c579865",
                f"Distance format {seq_distance.format.name} is not supported",
            )
        distances = json.loads(seq_distance.content)
        for profile_id_str, distance in distances.items():
            if profile_id_str not in tree_profile_id_idx_map:
                # Distance to a sequence not in the list of seq_ids
                continue
            j = tree_profile_id_idx_map[profile_id_str]
            # Go only up to max_stored_distance in distance matrix, even if this
            # actual stored distance is larger, e.g. because max_stored_distance
            # was higher in the past. TODO: parameterise this cutoff.
            distance = min(distance, max_stored_distance)
            k = _get_condensed_distance_matrix_index(i, j, n_seqs_with_distances)
            condensed_distance_matrix[k] = distance
    return condensed_distance_matrix, tree_profile_ids, tree_leaf_names


def _build_component_condensed_distance_matrix(
    tree_data: _TreeDistanceData,
    component: list[int],
) -> np.ndarray:
    """Build one component's condensed matrix with the configured distance cap."""
    component_index = {
        profile_index: local_index
        for local_index, profile_index in enumerate(component)
    }
    matrix_size = len(component) * (len(component) - 1) // 2
    # Missing distances within a component retain the configured cap.
    condensed_matrix = np.full(
        matrix_size,
        tree_data.max_stored_distance,
        dtype=float,
    )

    # Fill in the condensed matrix with the actual distances for this component.
    for profile_index in component:
        local_index = component_index[profile_index]
        for target_index, distance in tree_data.distances[profile_index].items():
            local_target_index = component_index.get(target_index)
            if local_target_index is None or local_index >= local_target_index:
                continue
            matrix_index = _get_condensed_distance_matrix_index(
                local_index,
                local_target_index,
                len(component),
            )
            condensed_matrix[matrix_index] = distance
    return condensed_matrix


def _convert_cluster_node(
    node: ClusterNode,
    local_to_global_index: list[int],
    next_internal_id: int,
) -> tuple[ClusterNode, int]:
    """Copy a SciPy cluster tree and map its leaves to the requested order."""
    if node.is_leaf():
        return (
            ClusterNode(local_to_global_index[node.id], dist=node.dist),
            next_internal_id,
        )

    # Recursively convert the left and right subtrees, mapping local leaf indices to global ones.
    left_node, next_internal_id = _convert_cluster_node(
        cast(ClusterNode, node.get_left()),
        local_to_global_index,
        next_internal_id,
    )
    # Recursively convert the right subtree.
    right_node, next_internal_id = _convert_cluster_node(
        cast(ClusterNode, node.get_right()),
        local_to_global_index,
        next_internal_id,
    )
    # Create a new internal node with the converted left and right subtrees.
    converted_node = ClusterNode(
        next_internal_id,
        left=left_node,
        right=right_node,
        dist=node.dist,
        count=node.count,
    )
    return converted_node, next_internal_id + 1


def _calculate_hierarchical_components_newick(
    tree_algorithm: enum.TreeAlgorithm,
    tree_data: _TreeDistanceData,
) -> str:
    """Calculate component trees and join them at the stored-distance limit.

    The linked profiles within each component have distances below the cap.
    All distances between components equal the cap, so those components merge
    only at the final height for single and average linkage.
    """
    scipy_tree_algorithm_code_map = {
        enum.TreeAlgorithm.SLINK: "single",
        enum.TreeAlgorithm.UPGMA: "average",
    }
    if len(tree_data.components) == 1:
        condensed_matrix = _build_component_condensed_distance_matrix(
            tree_data,
            tree_data.components[0],
        )
        return _calculate_newick_repr(
            tree_algorithm,
            condensed_matrix,
            tree_data.leaf_names,
        )

    sys_recursion_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(sys_recursion_limit + len(tree_data.profile_ids) + 1)
    try:
        component_roots: list[ClusterNode] = []
        next_internal_id = len(tree_data.profile_ids)
        linkage_method = scipy_tree_algorithm_code_map[tree_algorithm]

        # Build and release one component matrix before calculating the next.
        for component in tree_data.components:
            if len(component) == 1:
                component_roots.append(ClusterNode(component[0], dist=0.0))
                continue

            condensed_matrix = _build_component_condensed_distance_matrix(
                tree_data,
                component,
            )
            linkage_result = scipy.cluster.hierarchy.linkage(
                condensed_matrix,
                linkage_method,
            )
            local_root = cast(
                ClusterNode,
                scipy.cluster.hierarchy.to_tree(linkage_result, False),
            )
            global_root, next_internal_id = _convert_cluster_node(
                local_root,
                component,
                next_internal_id,
            )
            component_roots.append(global_root)
            del condensed_matrix, linkage_result, local_root

        # Merge roots in stable pairs at the cap, carrying any odd root forward.
        while len(component_roots) > 1:
            merged_roots: list[ClusterNode] = []
            for component_index in range(0, len(component_roots) - 1, 2):
                left_root = component_roots[component_index]
                right_root = component_roots[component_index + 1]
                merged_roots.append(
                    ClusterNode(
                        next_internal_id,
                        left=left_root,
                        right=right_root,
                        dist=tree_data.max_stored_distance,
                        count=left_root.count + right_root.count,
                    )
                )
                next_internal_id += 1
            if len(component_roots) % 2:
                merged_roots.append(component_roots[-1])
            component_roots = merged_roots

        root = component_roots[0]
        return _get_newick_repr_recursion(
            root,
            root.dist,
            tree_data.leaf_names,
        )
    finally:
        sys.setrecursionlimit(sys_recursion_limit)


def _calculate_newick_repr(
    tree_algorithm: enum.TreeAlgorithm,
    condensed_distance_matrix: np.ndarray,
    tree_leaf_names: list[str],
) -> str:
    """Calculate the Newick representation for a supported tree algorithm."""
    # Increase recursion limit to allow for larger trees
    sys_recursion_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(sys_recursion_limit + len(tree_leaf_names) + 1)
    scipy_tree_algorithm_code_map = {
        enum.TreeAlgorithm.SLINK: "single",
        enum.TreeAlgorithm.UPGMA: "average",
    }
    try:
        if tree_algorithm in scipy_tree_algorithm_code_map:
            linkage_result = scipy.cluster.hierarchy.linkage(
                condensed_distance_matrix,
                scipy_tree_algorithm_code_map[tree_algorithm],
            )
            tree = scipy.cluster.hierarchy.to_tree(linkage_result, False)
            return _get_newick_repr_recursion(tree, tree.dist, tree_leaf_names)
        if tree_algorithm == enum.TreeAlgorithm.NJ:
            tree = _build_neighbor_joining_tree(
                condensed_distance_matrix,
                tree_leaf_names,
            )
            # Neighbour joining can produce negative branch lengths
            # https://en.wikipedia.org/wiki/Neighbor_joining
            # https://www.researchgate.net/post/How-to-correct-negative-branches-from-neighbor-joining-method
            # These are corrected here by adding the single negative minimum branch length to all branches
            _correct_nj_tree_negative_branch_lengths_recursion(tree.clade)
            return tree.format("newick")  # type: ignore[no-untyped-call]
        raise exc.InvalidArgumentsError(
            "adca965a",
            f"{tree_algorithm.value} tree algorithm not yet implemented",
        )
    finally:
        # Always set recursion limit back to allow for larger trees
        sys.setrecursionlimit(sys_recursion_limit)


def _build_neighbor_joining_tree(
    condensed_distance_matrix: np.ndarray,
    tree_leaf_names: list[str],
) -> BioTree:
    """Build an uncorrected NJ tree from a condensed distance matrix."""
    distance_matrix = scipy.spatial.distance.squareform(condensed_distance_matrix)
    # Biopython expects square distances in lower-triangle row form.
    lower_triangle = [
        list(row[: index + 1]) for index, row in enumerate(distance_matrix)
    ]
    names = [str(name) for name in tree_leaf_names]
    distance_tree_constructor = DistanceTreeConstructor()  # type: ignore[no-untyped-call]
    bio_distance_matrix = DistanceMatrix(  # type: ignore[no-untyped-call]
        names,
        lower_triangle,
    )
    return distance_tree_constructor.nj(  # type: ignore[no-untyped-call]
        bio_distance_matrix
    )


def _calculate_neighbor_joining_components_newick(
    tree_data: _TreeDistanceData,
) -> str:
    """Join independently calculated NJ trees at one common root."""
    sys_recursion_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(sys_recursion_limit + len(tree_data.profile_ids) + 1)
    try:
        component_roots: list[Clade] = []
        # Equal half-cap limbs put any two component roots one cap apart.
        root_distance = tree_data.max_stored_distance / 2.0
        # Calculate each local NJ tree from its component alone.
        for component in tree_data.components:
            if len(component) == 1:
                # Single-profile component becomes a leaf with no branch length initially.
                component_root = Clade(  # type: ignore[no-untyped-call]
                    name=tree_data.leaf_names[component[0]],
                )
            else:
                # Multi-profile component: build its condensed distance matrix and NJ tree.
                component_matrix = _build_component_condensed_distance_matrix(
                    tree_data,
                    component,
                )
                component_leaf_names = [
                    tree_data.leaf_names[profile_index] for profile_index in component
                ]
                component_root = _build_neighbor_joining_tree(
                    component_matrix,
                    component_leaf_names,
                ).clade
                del component_matrix
            component_root.branch_length = root_distance
            component_roots.append(component_root)

        # Create the common root and attach all component roots as its children.
        root = Clade(  # type: ignore[no-untyped-call]
            clades=component_roots,
        )
        # Correct negative limbs once, after all local trees share the root.
        _correct_nj_tree_negative_branch_lengths_recursion(root)
        return BioTree(root, rooted=False).format("newick")  # type: ignore[no-untyped-call]
    finally:
        sys.setrecursionlimit(sys_recursion_limit)


def seq_service_calculate_phylogenetic_tree(
    self: BaseSeqService,
    cmd: command.CalculatePhylogeneticTreeCommand,
) -> model.PhylogeneticTree:
    """Build a phylogenetic tree from stored sequence-profile distances.

    Args:
        self: Sequence service providing repository access.
        cmd: Command identifying profiles, protocol, and tree algorithm.

    Returns:
        Tree containing the selected profiles and Newick representation.

    Raises:
        InvalidArgumentsError: Profile IDs are duplicated or the algorithm is unsupported.
    """
    # profiler = pyinstrument.Profiler(async_mode="enabled")
    # profiler.start()
    user_id = cmd.user.id if cmd.user else None
    seq_profile_ids = cmd.seq_profile_ids
    tree_algorithm = cmd.tree_algorithm
    protocol_id = cmd.protocol_id
    if len(set(seq_profile_ids)) != len(seq_profile_ids):
        raise exc.InvalidArgumentsError("f6ec74d0", "profile_ids must be unique")
    leaf_names = cmd.leaf_names if cmd.leaf_names else [str(x) for x in seq_profile_ids]

    # Handle transaction
    repository: BaseSeqRepository = self.repository  # type: ignore[assignment]
    seq_distances: list[model.SeqDistance]
    with repository.uow() as uow:
        # Filter provided seq_profile_ids by quality control result
        # TODO: Fix filtering for sa_sql quality mixin enum conversion
        # SA.QualityMixin.qc_result has Sa.String instead of sa.Integer.
        # Even with sa.Integer it is stored as string.
        # Sa.ContentMixin has a patermerized type (FormatType), which is handled differently. The issue may be here
        # seq_profile_ids: list[UUID] = (  # type: ignore[no-redef]
        #     repository.filter_seq_profiles_by_quality(
        #         uow,
        #         seq_profile_ids=seq_profile_ids,
        #         allowed_qc_results=cast(Any, cmd).allowed_qc_results,
        #     )
        # )

        # Retrieve genetic distance protocol
        protocol: model.Protocol = repository.crud(
            uow,
            user_id,
            model.Protocol,
            CrudOperation.READ_ONE,
            obj_ids=protocol_id,
        )

        # Special case: 0 or 1 sequences
        if len(seq_profile_ids) < 2:
            return model.PhylogeneticTree(
                id=self.generate_id(),  # type: ignore[arg-type]
                tree_algorithm=tree_algorithm,
                protocol_id=protocol_id,
                profile_ids=seq_profile_ids,
                leaf_names=leaf_names,
                newick_repr=f"({leaf_names[0]});" if seq_profile_ids else "();",
            )

        if tree_algorithm not in enum.TreeAlgorithmSet.DISTANCE_BASED.value:
            raise exc.InvalidArgumentsError(
                "1165f060", f"{tree_algorithm.value} tree algorithm not yet implemented"
            )

    seq_distances = seq_service_retrieve_seq_distances_by_seq_profiles(
        self,
        command.RetrieveSeqDistancesBySeqProfilesCommand(
            user=cmd.user,
            protocol_id=protocol_id,
            seq_profile_ids=seq_profile_ids,
        ),
    )

    # Stop transaction here, releasing resources, since the rest of the operations are in-memory and do not require database access. This also allows for better parallelisation if the tree calculation would be made asynchronous in the future, without the need to keep the transaction open for the entire duration of the tree calculation.
    if tree_algorithm in enum.TreeAlgorithmSet.DISTANCE_BASED.value:
        max_stored_distance = protocol.max_stored_distance
        assert max_stored_distance is not None
        tree_data = _build_tree_distance_data(
            seq_distances,
            seq_profile_ids,
            leaf_names,
            max_stored_distance,
        )

        # Handle sequences with no stored distances
        if len(tree_data.profile_ids) < 2:
            return model.PhylogeneticTree(
                id=self.generate_id(),  # type: ignore[arg-type]
                tree_algorithm=tree_algorithm,
                protocol_id=protocol_id,
                profile_ids=tree_data.profile_ids,
                leaf_names=tree_data.leaf_names,
                newick_repr=(
                    f"({tree_data.leaf_names[0]});" if tree_data.profile_ids else "();"
                ),
            )

        # Use the dense path when non-finite values make sparse calculation unsafe.
        if tree_data.requires_dense_fallback:
            condensed_distance_matrix, _, _ = _build_condensed_distance_matrix(
                seq_distances,
                seq_profile_ids,
                leaf_names,
                max_stored_distance,
            )
            newick_repr = _calculate_newick_repr(
                tree_algorithm,
                condensed_distance_matrix,
                tree_data.leaf_names,
            )
        elif tree_algorithm in {
            enum.TreeAlgorithm.SLINK,
            enum.TreeAlgorithm.UPGMA,
        }:
            newick_repr = _calculate_hierarchical_components_newick(
                tree_algorithm,
                tree_data,
            )
        elif tree_algorithm == enum.TreeAlgorithm.NJ:
            if len(tree_data.components) == 1:
                # Preserve the full-matrix NJ result when no split is possible.
                condensed_distance_matrix = _build_component_condensed_distance_matrix(
                    tree_data,
                    tree_data.components[0],
                )
                newick_repr = _calculate_newick_repr(
                    tree_algorithm,
                    condensed_distance_matrix,
                    tree_data.leaf_names,
                )
            else:
                newick_repr = _calculate_neighbor_joining_components_newick(tree_data)
        else:
            raise exc.InvalidArgumentsError(
                "adca965a",
                f"{tree_algorithm.value} tree algorithm not yet implemented",
            )
    else:
        raise exc.InvalidArgumentsError(
            "c6bcda1e", f"{tree_algorithm.value} tree algorithm not yet implemented"
        )
    phylogenetic_tree = model.PhylogeneticTree(
        id=self.generate_id(),  # type: ignore[arg-type]
        tree_algorithm=tree_algorithm,
        protocol_id=protocol_id,
        profile_ids=tree_data.profile_ids,
        leaf_names=tree_data.leaf_names,
        newick_repr=newick_repr,
    )
    # profiler.stop()
    # profiler.write_html(
    #     "./test/output/profile_calculate_phylogenetic_tree.html"
    # )
    return phylogenetic_tree


def _correct_nj_tree_negative_branch_lengths_recursion(clade: Any) -> None:
    """Correct a negative child branch length by adjusting its siblings.

    Only one sibling may have a negative branch length. The correction adds the
    negative branch length to all siblings.

    Args:
        clade: Biopython clade whose descendants are corrected recursively.

    Raises:
        ValueError: A clade has more than one negative child branch length.
    """
    # TODO: check if this is correct. Non-terminal branches may have their length
    # updated (extended). As a result their distance to other clades also
    # increases, even if the distance to the sibling that had the negative branch
    # length remains identical.
    if clade.is_terminal():
        return
    min_branch_length = 0
    for subclade in clade.clades:
        if subclade.branch_length < 0:
            if min_branch_length < 0:
                raise ValueError("More than one negative branch length in a clade")
            min_branch_length = subclade.branch_length
    if min_branch_length < 0:
        for subclade in clade.clades:
            subclade.branch_length -= min_branch_length
    for subclade in clade.clades:
        _correct_nj_tree_negative_branch_lengths_recursion(subclade)


def _get_newick_repr_recursion(
    node: ClusterNode, parent_dist: float, leaf_names: list[str], newick: str = ""
) -> str:
    """Convert sciply.cluster.hierarchy.to_tree()-output to Newick format.

    :param node: output of sciply.cluster.hierarchy.to_tree()
    :param parent_dist: output of sciply.cluster.hierarchy.to_tree().dist
    :param leaf_names: list of leaf names
    :param newick: leave empty, this variable is used in recursion.
    :returns: tree in Newick format
    """
    # Linkage node distances are heights, so each branch is parent minus child.
    if node.is_leaf():
        return f"{leaf_names[node.id]}:{parent_dist - node.dist:.2f}{newick}"
    if newick:
        newick = f"):{parent_dist - node.dist:.2f}{newick}"
    else:
        newick = ");"
    newick = _get_newick_repr_recursion(
        cast(ClusterNode, node.get_left()),
        node.dist,
        leaf_names,
        newick=newick,
    )
    newick = _get_newick_repr_recursion(
        cast(ClusterNode, node.get_right()),
        node.dist,
        leaf_names,
        newick=f",{newick}",
    )
    newick = f"({newick}"
    return newick
