"""Implement seqdb sequence service behavior for SeqDistance retrieval (and Phylogenetic tree calculation)."""

import json

from gen_epix.fastapp.enum import CrudOperation
from gen_epix.filter.composite import CompositeFilter
from gen_epix.filter.enum import LogicalOperator
from gen_epix.filter.equals_uuid import EqualsUuidFilter
from gen_epix.filter.uuid_set import UuidSetFilter
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.domain.repository.seq import BaseSeqRepository
from gen_epix.seqdb.domain.service.seq import BaseSeqService


def seq_service_retrieve_seq_distances_by_seq_profiles(
    self: BaseSeqService,
    cmd: command.RetrieveSeqDistancesBySeqProfilesCommand,
) -> list[model.FilteredSeqDistance]:
    """Return a QC flag for each stored row and filter both endpoints for QC subsets."""
    user_id = cmd.user.id if cmd.user else None
    repository: BaseSeqRepository = self.repository  # type: ignore[assignment]
    with repository.uow() as uow:
        retval: list[model.SeqDistance] = repository.crud(
            uow,
            user_id,
            model.SeqDistance,
            CrudOperation.READ_ALL,
            filter=CompositeFilter(
                filters=[
                    UuidSetFilter(
                        key="seq_profile_id",
                        members=frozenset(cmd.seq_profile_ids),
                    ),
                    EqualsUuidFilter(
                        key="protocol_id",
                        value=cmd.protocol_id,
                    ),
                ],
                operator=LogicalOperator.AND,
            ),
        )
        # @ABAC: remove non-readable seq_profile_ids from SeqDistance.content
        # TODO: apply ABAC once the access control logic is implemented
        if not retval:
            return []
        all_qc = cmd.allowed_qc_results == enum.QualityControlResultSet.ALL.value
        if all_qc and not cmd.filter_other_seq_profiles:
            # Trusted rows already satisfy SeqDistance. Keep nested models and raw JSON.
            return [
                model.FilteredSeqDistance.model_construct(
                    **vars(row), is_qc_excluded=False
                )
                for row in retval
            ]

        # Batch retrieval must check the QC of external targets too.
        allowed = set(cmd.seq_profile_ids)
        if not cmd.filter_other_seq_profiles:
            for row in retval:
                allowed.update(row.get_profile_distance_map())
        if not all_qc:
            allowed = set(
                repository.filter_seq_profiles_by_quality(
                    uow, list(allowed), cmd.allowed_qc_results
                )
            )

    # Project copies only: the dictionary repository can return shared objects.
    filtered: list[model.FilteredSeqDistance] = []
    for row in retval:
        excluded = row.seq_profile_id not in allowed
        content = (
            {}
            if excluded
            else {
                str(target): distance
                for target, distance in row.get_profile_distance_map().items()
                if target in allowed
            }
        )
        filtered.append(
            model.FilteredSeqDistance.model_construct(
                **{
                    **vars(row),
                    "content": json.dumps(content),
                    "is_qc_excluded": excluded,
                }
            )
        )
    return filtered
