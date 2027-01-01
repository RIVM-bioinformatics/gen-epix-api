"""Calculate and cut Newick trees with SparseTreeCalculator using in-memory inputs."""

import json
import math
import re
from collections.abc import Iterator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal
from io import StringIO
from uuid import UUID, uuid4

from gen_epix.seqdb.domain import enum, exc, model
from gen_epix.seqdb.domain.model.seq.profile import NULL_ID

try:
    import numpy as np
    import scipy  # type: ignore[import-untyped]
    from Bio.Phylo.BaseTree import Clade  # type: ignore[import-untyped]
    from Bio.Phylo.BaseTree import Tree as BioTree
    from Bio.Phylo.NewickIO import token_dict  # type: ignore[import-untyped]
    from Bio.Phylo.TreeConstruction import DistanceMatrix, DistanceTreeConstructor  # type: ignore[import-untyped]
    from scipy.cluster.hierarchy import ClusterNode  # type: ignore[import-untyped]
except ModuleNotFoundError as error:
    if error.name not in {"numpy", "scipy", "Bio"}:
        raise
    raise ModuleNotFoundError(
        'Install "gen-epix[tree]" for local tree calculation'
    ) from error

type _DistanceRow = model.SeqDistance | model.BasicSeqDistance


@dataclass(slots=True)
class _TreeDistanceData:
    """Represents sparse distances and connected profile groups for one tree."""

    profile_ids: list[UUID]
    leaf_names: list[str]
    max_stored_distance: float
    distances: list[dict[int, float]]
    components: list[list[int]]
    requires_dense_fallback: bool


@dataclass(slots=True)
class _OpenClade:
    """Track an unfinished subtree and its provisional cuts in the input string."""

    start: int
    first_cut: int
    height: Decimal | None = None


class SparseTreeCalculator:
    """Encapsulates stateless tree calculation and cutting for services and clients."""

    _LABEL = re.compile(r"'(?:[^']|'')*+'|[^\s()\[\]':;,]+")
    _LENGTH = re.compile(r":[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")

    @classmethod
    def calculate(  # pylint: disable=too-many-arguments
        cls,
        *,
        max_stored_distance: float | None,
        seq_distances: Sequence[_DistanceRow],
        tree_algorithm: enum.TreeAlgorithm,
        qc_excluded_profile_ids: AbstractSet[UUID] | None = None,
        leaf_names: list[str] | None = None,
        protocol_id: UUID = NULL_ID,
        tree_id: UUID | None = None,
    ) -> model.PhylogeneticTree:
        """Build a tree from authorized rows and precomputed QC selections.

        Args:
            max_stored_distance: Cap for missing or larger distances, required for
                multi-profile calculations.
            seq_distances: Stored profile rows or basic rows in leaf order.
                A filtered row's QC exclusion overrides eligibility for its source.
                Targets outside the selection are ignored.
            tree_algorithm: Algorithm to use for the tree.
            qc_excluded_profile_ids: Additional exclusions, including IDs without rows.
            leaf_names: One label per input row before exclusions. Defaults to IDs.
            protocol_id: Protocol to report and check, or NULL_ID if unspecified.
            tree_id: Result identifier. Defaults to a fresh UUID4.

        Returns:
            Tree and ordered metadata, without modifying caller data.

        Raises:
            InvalidArgumentsError: Inputs disagree or the algorithm or format is unsupported.
            ValueError: Distance content or local NJ branch lengths are invalid.
        """
        source_ids = [cls._row_id(row) for row in seq_distances]
        if len(set(source_ids)) != len(source_ids):
            raise exc.InvalidArgumentsError("9b2fddbd", "profile_ids must be unique")
        if leaf_names is not None and len(leaf_names) != len(source_ids):
            raise ValueError("leaf_names must have one entry per distance row")

        # Check stored rows against one protocol even when no ID was supplied.
        excluded_ids = set(qc_excluded_profile_ids or ())
        expected_protocol = None if protocol_id == NULL_ID else protocol_id
        for row in seq_distances:
            if not isinstance(row, model.SeqDistance):
                continue
            if expected_protocol is None:
                expected_protocol = row.protocol_id
            elif row.protocol_id != expected_protocol:
                raise exc.InvalidArgumentsError(
                    "7c490e70", "Distance rows must match the same protocol"
                )
            if isinstance(row, model.FilteredSeqDistance) and row.is_qc_excluded:
                excluded_ids.add(row.seq_profile_id)

        # Keep original label positions even when QC removes intermediate profiles.
        profile_ids = [x for x in source_ids if x not in excluded_ids]
        names = [
            leaf_names[i] if leaf_names is not None else str(profile_id)
            for i, profile_id in enumerate(source_ids)
            if profile_id not in excluded_ids
        ]
        if len(profile_ids) > 1:
            if tree_algorithm not in enum.TreeAlgorithmSet.DISTANCE_BASED.value:
                raise exc.InvalidArgumentsError(
                    "c6bcda1e",
                    f"{tree_algorithm.value} tree algorithm not yet implemented",
                )
            if max_stored_distance is None:
                raise exc.InvalidArgumentsError(
                    "d8896543", "Missing maximum stored distance"
                )
            data = cls._build_tree_distance_data(
                seq_distances, profile_ids, names, max_stored_distance
            )
            newick = cls._calculate_components(tree_algorithm, data, seq_distances)
        else:
            newick = f"({cls._quote_label(names[0])});" if names else "();"

        return model.PhylogeneticTree(
            id=tree_id if tree_id is not None else uuid4(),
            tree_algorithm=tree_algorithm,
            protocol_id=protocol_id,
            profile_ids=profile_ids,
            qc_excluded_profile_ids=[x for x in source_ids if x in excluded_ids]
            + sorted(excluded_ids.difference(source_ids)),
            leaf_names=names,
            newick_repr=newick,
        )

    @classmethod
    def cut_newick(cls, newick: str, *, height: float) -> list[str]:
        """Return maximal rooted subtrees at or below the given height.

        Args:
            newick: One tree in the calculator's Newick dialect.
            height: Inclusive maximum signed path length to a descendant leaf.

        Returns:
            Standalone trees in input order without incoming stems. An eligible
            ancestor takes precedence even above a negative connector.

        Raises:
            ValueError: The cutoff is negative or non-finite, or the tree is
                malformed or missing required branch lengths.
        """
        if not math.isfinite(height) or height < 0:
            raise ValueError("Cut height must be finite and non-negative")
        text = newick.strip()
        if text == "();":
            return []
        if (
            text.startswith("(")
            and text.endswith(");")
            and cls._LABEL.fullmatch(text, 1, len(text) - 2)
        ):
            return [text]

        # Keep only spans until the final forest is known, even on a deep chain.
        cutoff = Decimal(str(height))
        stack: list[_OpenClade] = []
        cuts: list[tuple[int, int, bool]] = []
        pos = 0
        closing = False
        while True:
            if not closing and text.startswith("(", pos):
                stack.append(_OpenClade(pos, len(cuts)))
                pos += 1
                continue

            # A closing parenthesis completes an internal node, including its label.
            clade = stack.pop() if closing else _OpenClade(pos, len(cuts), Decimal(0))
            pos = cls._read_label_end(text, pos, optional=closing)
            assert clade.height is not None
            if clade.height <= cutoff:
                # Replace provisional descendant cuts, also for signed NJ edges.
                del cuts[clade.first_cut :]
                cuts.append((clade.start, pos, not closing))

            # Propagate the longest signed path, excluding the overall root stem.
            length, pos = cls._read_length(text, pos)
            if not stack:
                if pos != len(text) - 1 or text[pos] != ";":
                    raise ValueError("Expected one semicolon-terminated Newick tree")
                break
            if length is None:
                raise ValueError(f"Missing Newick length at offset {pos}")
            parent = stack[-1]
            depth = clade.height + length
            if parent.height is None or depth > parent.height:
                parent.height = depth
            if pos >= len(text) or text[pos] not in ",)":
                raise ValueError(
                    f"Expected a comma or closing parenthesis at offset {pos}"
                )
            closing = text[pos] == ")"
            pos += 1

        return [
            f"({text[start:end]});" if leaf else f"{text[start:end]};"
            for start, end, leaf in cuts
        ]

    @classmethod
    def _read_label_end(cls, text: str, pos: int, *, optional: bool) -> int:
        """Return the offset after a label, which can be absent on internal nodes.

        Args:
            text: Serialized tree.
            pos: Start of the possible label.
            optional: Whether the node is internal.

        Returns:
            Offset of the next token.

        Raises:
            ValueError: A leaf has no label.
        """
        label = cls._LABEL.match(text, pos)
        if label:
            return label.end()
        if optional:
            return pos
        raise ValueError(f"Expected a Newick label at offset {pos}")

    @classmethod
    def _read_length(cls, text: str, pos: int) -> tuple[Decimal | None, int]:
        """Read a signed stem without binary rounding at a cut boundary.

        Args:
            text: Serialized tree.
            pos: Offset after the node label.

        Returns:
            Optional length and offset of the next delimiter.

        Raises:
            ValueError: The length exceeds the finite range.
        """
        branch = cls._LENGTH.match(text, pos)
        if not branch:
            return None, pos
        length = text[pos + 1 : branch.end()]
        if not math.isfinite(float(length)):
            raise ValueError(f"Non-finite Newick length at offset {pos}")
        return Decimal(length), branch.end()

    @classmethod
    def _calculate_components(
        cls,
        algorithm: enum.TreeAlgorithm,
        data: _TreeDistanceData,
        distances: Sequence[_DistanceRow],
    ) -> str:
        """Select the sparse algorithm or use the dense non-finite fallback."""
        if data.requires_dense_fallback:
            matrix, _, _ = cls._build_condensed_distance_matrix(
                distances, data.profile_ids, data.leaf_names, data.max_stored_distance
            )
            return cls._calculate_newick_repr(algorithm, matrix, data.leaf_names)
        if algorithm in {enum.TreeAlgorithm.SLINK, enum.TreeAlgorithm.UPGMA}:
            return cls._calculate_hierarchical_components_newick(algorithm, data)
        if algorithm == enum.TreeAlgorithm.NJ:
            if len(data.components) == 1:
                # Preserve the standalone NJ root when no split is possible.
                matrix = cls._build_component_condensed_distance_matrix(
                    data, data.components[0]
                )
                return cls._calculate_newick_repr(algorithm, matrix, data.leaf_names)
            return cls._calculate_neighbor_joining_components_newick(data)
        raise cls._unsupported_algorithm(algorithm)

    @classmethod
    def _unsupported_algorithm(
        cls, algorithm: enum.TreeAlgorithm
    ) -> exc.InvalidArgumentsError:
        """Use the same error for unsupported dense and sparse calculations."""
        return exc.InvalidArgumentsError(
            "adca965a", f"{algorithm.value} tree algorithm not yet implemented"
        )

    @classmethod
    def _quote_label(cls, label: str) -> str:
        """Escape labels that would otherwise change the Newick structure."""
        if token_dict["unquoted node label"].fullmatch(label):
            return label
        return "'" + label.replace("'", "''") + "'"

    @classmethod
    def _get_condensed_distance_matrix_index(cls, i: int, j: int, n: int) -> int:
        """Return the condensed matrix offset for one unordered profile pair."""
        if i < j:
            i, j = j, i
        return n * j - j * (j + 1) // 2 + i - 1 - j

    @classmethod
    def _row_id(cls, row: _DistanceRow) -> UUID:
        """Use the profile ID for stored rows and the source ID for basic rows."""
        return row.seq_profile_id if isinstance(row, model.SeqDistance) else row.id

    @classmethod
    def _read_distances(cls, row: _DistanceRow) -> dict[str, float]:
        """Decode one profile distance map.

        Args:
            row: Stored distance row.

        Returns:
            Distances keyed by target profile ID.

        Raises:
            InvalidArgumentsError: The row format is unsupported.
            json.JSONDecodeError: The content is not JSON.
        """
        if isinstance(row, model.BasicSeqDistance):
            return {str(target): distance for target, distance in row.distances.items()}
        if row.format != enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP:
            raise exc.InvalidArgumentsError(
                "6c579865", f"Distance format {row.format.name} is not supported"
            )
        distances: dict[str, float] = json.loads(row.content)
        return distances

    @classmethod
    def _align_rows(
        cls,
        seq_distances: Sequence[_DistanceRow],
        seq_profile_ids: list[UUID],
        leaf_names: list[str],
    ) -> tuple[list[_DistanceRow], list[UUID], list[str]]:
        """Keep rows, IDs and labels in request order, omitting absent rows."""
        by_id = {cls._row_id(row): row for row in seq_distances}
        ids = [profile_id for profile_id in seq_profile_ids if profile_id in by_id]
        names = [
            name
            for name, profile_id in zip(leaf_names, seq_profile_ids)
            if profile_id in by_id
        ]
        return [by_id[profile_id] for profile_id in ids], ids, names

    @classmethod
    def _iter_capped_distances(
        cls,
        rows: Sequence[_DistanceRow],
        max_stored_distance: float,
    ) -> Iterator[tuple[int, int, float]]:
        """Yield directed distances in row order, restricted to retained profiles."""
        indices = {str(cls._row_id(row)): index for index, row in enumerate(rows)}
        for source, row in enumerate(rows):
            for target_id, distance in cls._read_distances(row).items():
                target = indices.get(target_id)
                if target is not None:
                    # Older rows may have been stored with a higher cutoff.
                    yield source, target, min(distance, max_stored_distance)

    @classmethod
    def _build_tree_distance_data(
        cls,
        seq_distances: Sequence[_DistanceRow],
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
        tree_seq_distances, tree_profile_ids, tree_leaf_names = cls._align_rows(
            seq_distances, seq_profile_ids, leaf_names
        )
        distances_by_profile: list[dict[int, float]] = [{} for _ in tree_profile_ids]
        non_finite_pairs: set[tuple[int, int]] = set()

        # Only below-cap pairs are stored, and each pair forms one undirected edge.
        for source, target, distance in cls._iter_capped_distances(
            tree_seq_distances, max_stored_distance
        ):
            if source == target:
                continue
            pair = (min(source, target), max(source, target))
            # A later directional value replaces both the edge and its fallback flag.
            if math.isfinite(distance):
                non_finite_pairs.discard(pair)
                if distance < max_stored_distance:
                    value = float(distance)
                    distances_by_profile[source][target] = value
                    distances_by_profile[target][source] = value
                    continue
            else:
                non_finite_pairs.add(pair)
            distances_by_profile[source].pop(target, None)
            distances_by_profile[target].pop(source, None)

        # Identify connected components in the sparse distance graph.
        return _TreeDistanceData(
            profile_ids=tree_profile_ids,
            leaf_names=tree_leaf_names,
            max_stored_distance=max_stored_distance,
            distances=distances_by_profile,
            components=cls._find_distance_components(
                distances_by_profile, len(tree_profile_ids)
            ),
            requires_dense_fallback=(
                bool(non_finite_pairs) or not math.isfinite(max_stored_distance)
            ),
        )

    @classmethod
    def _find_distance_components(
        cls,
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
                source_root = cls._find_component_root(parent, source_index)
                target_root = cls._find_component_root(parent, target_index)
                if source_root != target_root:
                    parent[max(source_root, target_root)] = min(
                        source_root, target_root
                    )

        # Compress paths for all profile indices to ensure accurate component roots.
        components_by_root: dict[int, list[int]] = {}
        for profile_index in range(n_profiles):
            root = cls._find_component_root(parent, profile_index)
            components_by_root.setdefault(root, []).append(profile_index)
        return sorted(components_by_root.values(), key=lambda component: component[0])

    @classmethod
    def _find_component_root(cls, parent: list[int], profile_index: int) -> int:
        """Find and compress one profile's disjoint-set root."""
        while parent[profile_index] != profile_index:
            parent[profile_index] = parent[parent[profile_index]]
            profile_index = parent[profile_index]
        return profile_index

    @classmethod
    def _build_condensed_distance_matrix(
        cls,
        seq_distances: Sequence[_DistanceRow],
        seq_profile_ids: list[UUID],
        leaf_names: list[str],
        max_stored_distance: float,
    ) -> tuple[np.ndarray, list[UUID], list[str]]:
        """Build the condensed matrix for profiles that have stored distances."""
        tree_seq_distances, tree_profile_ids, tree_leaf_names = cls._align_rows(
            seq_distances, seq_profile_ids, leaf_names
        )
        n_seqs_with_distances = len(tree_profile_ids)
        condensed_distance_matrix = max_stored_distance * np.ones(
            (int(n_seqs_with_distances * (n_seqs_with_distances - 1) / 2),),
            dtype=float,
        )

        # Populate the condensed distance matrix with the capped distances.
        for i, j, distance in cls._iter_capped_distances(
            tree_seq_distances, max_stored_distance
        ):
            k = cls._get_condensed_distance_matrix_index(i, j, n_seqs_with_distances)
            condensed_distance_matrix[k] = distance
        return condensed_distance_matrix, tree_profile_ids, tree_leaf_names

    @classmethod
    def _build_component_condensed_distance_matrix(
        cls,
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
                matrix_index = cls._get_condensed_distance_matrix_index(
                    local_index,
                    local_target_index,
                    len(component),
                )
                condensed_matrix[matrix_index] = distance
        return condensed_matrix

    @classmethod
    def _single_linkage_roots(cls, tree_data: _TreeDistanceData) -> list[ClusterNode]:
        """Recover single-linkage merges from a minimum spanning forest."""
        size = len(tree_data.profile_ids)
        edges = np.fromiter(
            (
                (i, j, distance)
                for i, row in enumerate(tree_data.distances)
                for j, distance in row.items()
                if i < j
            ),
            dtype=[("source", np.intp), ("target", np.intp), ("distance", float)],
        )

        # Positive ranks preserve zero distances and break ties in request order.
        edges = edges[np.lexsort((edges["target"], edges["source"], edges["distance"]))]
        graph = scipy.sparse.csr_matrix(
            (
                np.arange(1, len(edges) + 1, dtype=float),
                (edges["source"], edges["target"]),
            ),
            shape=(size, size),
        )
        forest = scipy.sparse.csgraph.minimum_spanning_tree(graph, overwrite=True)

        # At each distance the forest connects exactly the same groups as the graph.
        parent = list(range(size))
        roots = [ClusterNode(i) for i in range(size)]
        for node_id, rank in enumerate(np.sort(forest.data), start=size):
            source, target, distance = edges[int(rank) - 1]
            left = cls._find_component_root(parent, int(source))
            right = cls._find_component_root(parent, int(target))
            if roots[left].id > roots[right].id:
                left, right = right, left
            roots[left] = ClusterNode(
                node_id, roots[left], roots[right], float(distance)
            )
            parent[right] = left
        return [
            roots[cls._find_component_root(parent, group[0])]
            for group in tree_data.components
        ]

    @classmethod
    def _average_linkage_root(
        cls, tree_data: _TreeDistanceData, component: list[int]
    ) -> ClusterNode:
        """Calculate one component and map its leaf IDs back to request order."""
        if len(component) == 1:
            return ClusterNode(component[0])
        matrix = cls._build_component_condensed_distance_matrix(tree_data, component)
        linkage = scipy.cluster.hierarchy.linkage(matrix, "average")
        root, nodes = scipy.cluster.hierarchy.to_tree(linkage, rd=True)
        for local_index, profile_index in enumerate(component):
            nodes[local_index].id = profile_index
        return root

    @classmethod
    def _calculate_hierarchical_components_newick(
        cls,
        tree_algorithm: enum.TreeAlgorithm,
        tree_data: _TreeDistanceData,
    ) -> str:
        """Calculate component trees and join them at the stored-distance limit.

        The linked profiles within each component have distances below the cap.
        All distances between components equal the cap, so those components merge
        only at the final height for single and average linkage.
        """
        if tree_algorithm == enum.TreeAlgorithm.SLINK:
            roots = cls._single_linkage_roots(tree_data)
        else:
            # Release each average-linkage matrix before allocating the next.
            roots = [
                cls._average_linkage_root(tree_data, group)
                for group in tree_data.components
            ]

        # Merge roots in stable pairs at the cap, carrying any odd root forward.
        next_id = 2 * len(tree_data.profile_ids) - len(roots)
        while len(roots) > 1:
            merged = []
            for left, right in zip(roots[::2], roots[1::2]):
                merged.append(
                    ClusterNode(next_id, left, right, tree_data.max_stored_distance)
                )
                next_id += 1
            if len(roots) % 2:
                merged.append(roots[-1])
            roots = merged
        return cls._write_linkage_newick(roots[0], tree_data.leaf_names)

    @classmethod
    def _calculate_newick_repr(
        cls,
        tree_algorithm: enum.TreeAlgorithm,
        condensed_distance_matrix: np.ndarray,
        tree_leaf_names: list[str],
    ) -> str:
        """Calculate the Newick representation for a supported tree algorithm."""
        scipy_tree_algorithm_code_map = {
            enum.TreeAlgorithm.SLINK: "single",
            enum.TreeAlgorithm.UPGMA: "average",
        }
        if tree_algorithm in scipy_tree_algorithm_code_map:
            linkage_result = scipy.cluster.hierarchy.linkage(
                condensed_distance_matrix, scipy_tree_algorithm_code_map[tree_algorithm]
            )
            return cls._write_linkage_newick(
                scipy.cluster.hierarchy.to_tree(linkage_result), tree_leaf_names
            )
        if tree_algorithm == enum.TreeAlgorithm.NJ:
            tree = cls._build_neighbor_joining_tree(
                condensed_distance_matrix, tree_leaf_names
            )
            cls._correct_nj_subtree_and_get_depth(tree.clade)
            return cls._write_nj_newick(tree.clade)
        raise cls._unsupported_algorithm(tree_algorithm)

    @classmethod
    def _build_neighbor_joining_tree(
        cls,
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

    @classmethod
    def _calculate_neighbor_joining_components_newick(
        cls,
        tree_data: _TreeDistanceData,
    ) -> str:
        """Join independently calculated NJ trees at one common root."""
        component_roots: list[Clade] = []
        for component in tree_data.components:
            names = [tree_data.leaf_names[i] for i in component]
            if len(component) == 1:
                component_root = Clade(name=names[0])  # type: ignore[no-untyped-call]
            else:
                matrix = cls._build_component_condensed_distance_matrix(
                    tree_data, component
                )
                component_root = cls._build_neighbor_joining_tree(matrix, names).clade
                del matrix

            # A negative connector preserves local lengths when the subtree exceeds the cap.
            depth = cls._correct_nj_subtree_and_get_depth(component_root)
            component_root.branch_length = tree_data.max_stored_distance - depth
            component_roots.append(component_root)
        root = Clade(clades=component_roots)  # type: ignore[no-untyped-call]
        return cls._write_nj_newick(root)

    @classmethod
    def _correct_nj_branch_lengths(cls, clade: Clade) -> None:
        """Correct a negative child branch length by adjusting its siblings.

        Only one sibling may have a negative branch length. The correction adds the
        magnitude of the negative branch length to all siblings.

        Args:
            clade: Biopython clade whose direct children are corrected in place.

        Raises:
            ValueError: A clade has more than one negative child branch length.
        """
        # TODO: check if this is correct. Non-terminal branches may have their length
        # updated (extended). As a result their distance to other clades also
        # increases, even if the distance to the sibling that had the negative branch
        # length remains identical.
        min_branch_length = 0
        for subclade in clade.clades:
            if subclade.branch_length < 0:
                if min_branch_length < 0:
                    raise ValueError("More than one negative branch length in a clade")
                min_branch_length = subclade.branch_length
        if min_branch_length < 0:
            for subclade in clade.clades:
                subclade.branch_length -= min_branch_length

    @classmethod
    def _correct_nj_subtree_and_get_depth(cls, root: Clade) -> float:
        """Correct local NJ branches in place and return the longest root-to-leaf path."""
        depth = 0.0
        pending = [(root, 0.0)]
        while pending:
            node, distance = pending.pop()
            if not node.clades:
                depth = max(depth, distance)
                continue
            cls._correct_nj_branch_lengths(node)
            for child in node.clades:
                pending.append((child, distance + child.branch_length))
        return depth

    @classmethod
    def _write_nj_newick(cls, root: Clade) -> str:
        """Emit Biopython-style NJ Newick without adjusting the connector lengths."""
        output = StringIO()
        pending: list[Clade | str] = [root]
        while pending:
            node = pending.pop()
            if isinstance(node, str):
                output.write(node)
                continue

            # Match Biopython's quoting and precision for generated NJ clades.
            label = node.name or ""
            if label:
                label = cls._quote_label(label)
            suffix = f"{label}:{node.branch_length or 0.0:.8g}"
            if not node.clades:
                output.write(suffix)
                continue

            output.write("(")
            pending.append(")" + suffix)
            for index in range(len(node.clades) - 1, -1, -1):
                pending.append(node.clades[index])
                if index:
                    pending.append(",")
        output.write(";\n")
        return output.getvalue()

    @classmethod
    def _write_linkage_newick(cls, root: ClusterNode, leaf_names: list[str]) -> str:
        """Emit linkage heights as branch lengths in the original right-first order."""
        output = StringIO()
        pending: list[tuple[ClusterNode, float] | str] = [(root, root.dist)]
        while pending:
            item = pending.pop()
            if isinstance(item, str):
                output.write(item)
                continue
            node, parent_height = item
            length = parent_height - node.dist
            if node.is_leaf():
                output.write(f"{cls._quote_label(leaf_names[node.id])}:{length:.2f}")
                continue

            # Delay the branch suffix until both children have been written.
            output.write("(")
            pending.append(")" if node is root else f"):{length:.2f}")
            pending.append((node.left, node.dist))
            pending.append(",")
            pending.append((node.right, node.dist))
        output.write(";")
        return output.getvalue()
