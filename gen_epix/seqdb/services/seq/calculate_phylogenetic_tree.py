"""Implement seqdb sequence service behavior for services.seq.calculate_phylogenetic_tree."""

from uuid import UUID

from gen_epix.commondb.domain import exc
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.repository.seq import BaseSeqRepository
from gen_epix.seqdb.domain.service.seq import BaseSeqService
from gen_epix.seqdb.services.seq.retrieve_seq_distances_by_seq_profiles import (
    seq_service_retrieve_seq_distances_by_seq_profiles,
)
from gen_epix.seqdb.sparse_tree_calculator import SparseTreeCalculator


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
    user_id = cmd.user.id if cmd.user else None
    seq_profile_ids = cmd.seq_profile_ids
    tree_algorithm = cmd.tree_algorithm
    protocol_id = cmd.protocol_id
    if len(set(seq_profile_ids)) != len(seq_profile_ids):
        raise exc.InvalidArgumentsError("f6ec74d0", "profile_ids must be unique")

    # Handle transaction
    repository: BaseSeqRepository = self.repository  # type: ignore[assignment]
    rows: dict[UUID, model.BasicSeqDistance | model.FilteredSeqDistance] = {}
    with repository.uow() as uow:
        # Retrieve genetic distance protocol
        protocol: model.Protocol = repository.crud(
            uow,
            user_id,
            model.Protocol,
            CrudOperation.READ_ONE,
            obj_ids=protocol_id,
        )

        # Resolve QC while the repository is available.
        allowed_ids = set(
            repository.filter_seq_profiles_by_quality(
                uow, seq_profile_ids, cmd.allowed_qc_results
            )
        )
        # Unknown IDs also fail the allowed query, but have no QC result to report.
        excluded_ids = [x for x in seq_profile_ids if x not in allowed_ids]
        rejected_ids: set[UUID] = set()
        if excluded_ids:
            rejected_ids = set(
                repository.filter_seq_profiles_by_quality(
                    uow,
                    excluded_ids,
                    set(enum.QualityControlResult) - cmd.allowed_qc_results,
                )
            )

    # Only original singleton requests bypass the stored-row requirement.
    if allowed_ids and len(seq_profile_ids) == 1:
        rows[seq_profile_ids[0]] = model.BasicSeqDistance(
            id=seq_profile_ids[0], distances={}
        )
    elif allowed_ids:
        if tree_algorithm not in enum.TreeAlgorithmSet.DISTANCE_BASED.value:
            raise exc.InvalidArgumentsError(
                "1165f060", f"{tree_algorithm.value} tree algorithm not yet implemented"
            )
        seq_distances = seq_service_retrieve_seq_distances_by_seq_profiles(
            self,
            command.RetrieveSeqDistancesBySeqProfilesCommand(
                user=cmd.user,
                protocol_id=protocol_id,
                seq_profile_ids=[x for x in seq_profile_ids if x in allowed_ids],
                # The calculator already ignores targets outside the selected rows.
                filter_other_seq_profiles=False,
            ),
        )
        rows.update(
            (row.seq_profile_id, row)
            for row in seq_distances
            if row.seq_profile_id in allowed_ids
        )

    # Repository order is independent of request order and custom leaf labels.
    tree = SparseTreeCalculator.calculate(
        tree_algorithm=tree_algorithm,
        protocol_id=protocol_id,
        max_stored_distance=protocol.max_stored_distance,
        seq_distances=[rows[x] for x in seq_profile_ids if x in rows],
        leaf_names=(
            [
                cmd.leaf_names[i]
                for i, profile_id in enumerate(seq_profile_ids)
                if profile_id in rows
            ]
            if cmd.leaf_names is not None
            else None
        ),
        tree_id=self.generate_id(),  # type: ignore[arg-type]
    )
    # Rejected profiles were not fetched, but still belong in the ordered metadata.
    rejected_ids.update(tree.qc_excluded_profile_ids)
    tree.qc_excluded_profile_ids = [x for x in seq_profile_ids if x in rejected_ids]
    return tree
