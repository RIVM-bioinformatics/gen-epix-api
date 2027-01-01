import json
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.model.organization import User
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.filter.composite import CompositeFilter
from gen_epix.filter.enum import LogicalOperator
from gen_epix.filter.equals_uuid import EqualsUuidFilter
from gen_epix.filter.uuid_set import UuidSetFilter
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.services.seq.retrieve_seq_distances_by_seq_profiles import (
    seq_service_retrieve_seq_distances_by_seq_profiles,
)


class _RepositoryStub:
    def __init__(
        self,
        distances: list[model.SeqDistance],
        profile_ids: list[UUID],
        protocol_id: UUID,
        user_id: UUID | None,
    ) -> None:
        self.distances = distances
        self.quality: dict[UUID, enum.QualityControlResult] = {}
        self.profile_ids = frozenset(profile_ids)
        self.protocol_id = protocol_id
        self.user_id = user_id

    def uow(self) -> _RepositoryStub:
        return self

    def filter_seq_profiles_by_quality(
        self,
        _uow: object,
        seq_profile_ids: list[UUID],
        allowed_qc_results: set[enum.QualityControlResult],
    ) -> list[UUID]:
        """Give the first source and one external target passing QC."""
        return [x for x in seq_profile_ids if self.quality[x] in allowed_qc_results]

    def __enter__(self) -> _RepositoryStub:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def crud(
        self,
        _uow: object,
        user_id: object,
        model_class: type[object],
        operation: CrudOperation,
        **kwargs: object,
    ) -> list[model.SeqDistance]:
        assert user_id == self.user_id
        assert model_class is model.SeqDistance
        assert operation is CrudOperation.READ_ALL
        distance_filter = kwargs["filter"]
        assert isinstance(distance_filter, CompositeFilter)
        assert distance_filter.operator is LogicalOperator.AND
        profile_filter, protocol_filter = distance_filter.filters
        assert isinstance(profile_filter, UuidSetFilter)
        assert profile_filter.key == "seq_profile_id"
        assert profile_filter.members == self.profile_ids
        assert isinstance(protocol_filter, EqualsUuidFilter)
        assert protocol_filter.key == "protocol_id"
        assert protocol_filter.value == self.protocol_id
        return self.distances


class _ServiceStub:
    def __init__(
        self,
        distances: list[model.SeqDistance],
        profile_ids: list[UUID],
        protocol_id: UUID,
        user_id: UUID | None = None,
    ) -> None:
        self.repository = _RepositoryStub(distances, profile_ids, protocol_id, user_id)


def test_retrieve_seq_distances_by_seq_profiles_returns_repository_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Project stored rows without parsing their content when all QC results pass."""
    protocol_id = uuid4()
    profile_ids = [uuid4(), uuid4()]
    distance = model.SeqDistance(
        id=uuid4(),
        sample_id=uuid4(),
        protocol_id=protocol_id,
        seq_profile_id=profile_ids[0],
        format=enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP,
        content=json.dumps({str(uuid4()): 1.5, str(profile_ids[1]): 3}),
    )
    second_distance = model.SeqDistance(
        id=uuid4(),
        sample_id=uuid4(),
        protocol_id=protocol_id,
        seq_profile_id=profile_ids[1],
        format=enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP,
        content=json.dumps({str(uuid4()): 2.5}),
    )
    distances = [distance, second_distance]
    service = _ServiceStub(distances, profile_ids, protocol_id)
    cmd = command.RetrieveSeqDistancesBySeqProfilesCommand(
        seq_profile_ids=profile_ids,
        protocol_id=protocol_id,
    )
    selected = seq_service_retrieve_seq_distances_by_seq_profiles(service, cmd)  # type: ignore[arg-type]
    assert selected[0].get_profile_distance_map() == {profile_ids[1]: 3}
    assert selected[1].get_profile_distance_map() == {}
    assert not selected[1].is_qc_excluded

    cmd.filter_other_seq_profiles = False
    monkeypatch.setattr(
        model.SeqDistance,
        "get_profile_distance_map",
        lambda self: pytest.fail("The all-QC path must not decode stored maps"),
    )
    result = seq_service_retrieve_seq_distances_by_seq_profiles(service, cmd)  # type: ignore[arg-type]

    for projected, stored in zip(result, distances, strict=True):
        assert isinstance(projected, model.FilteredSeqDistance)
        assert projected.model_dump() == {
            **stored.model_dump(),
            "is_qc_excluded": False,
        }
        assert projected.format is stored.format
        assert "is_qc_excluded" not in vars(stored)


@pytest.mark.parametrize("filter_others", [True, False])
def test_qc_filters_sources_and_external_targets_without_changing_storage(
    monkeypatch: pytest.MonkeyPatch,
    filter_others: bool,
) -> None:
    """A batch keeps passing external targets but never rejected sources or targets."""
    source, rejected, external, other, protocol = [uuid4() for _ in range(5)]
    content = json.dumps({str(rejected): 1, str(external): 2, str(other): 3})
    rows = [
        model.SeqDistance.model_validate(
            {
                "id": uuid4(),
                "sample_id": uuid4(),
                "protocol_id": protocol,
                "seq_profile_id": profile_id,
                "format": enum.SeqDistanceFormat.PROFILE_DISTANCE_MAP,
                "content": content,
            }
        )
        for profile_id in [source, rejected]
    ]
    service = _ServiceStub(rows, [source, rejected], protocol)
    service.repository.quality = {
        source: enum.QualityControlResult.PASS,
        rejected: enum.QualityControlResult.FAIL,
        external: enum.QualityControlResult.PASS,
        other: enum.QualityControlResult.WARN,
    }
    cmd = command.RetrieveSeqDistancesBySeqProfilesCommand(
        seq_profile_ids=[source, rejected],
        protocol_id=protocol,
        filter_other_seq_profiles=filter_others,
        allowed_qc_results={enum.QualityControlResult.PASS},
    )
    with monkeypatch.context() as scoped:
        scoped.setattr(
            model.FilteredSeqDistance,
            "get_profile_distance_map",
            lambda self: pytest.fail("Projected maps must not be revalidated"),
        )
        result = seq_service_retrieve_seq_distances_by_seq_profiles(service, cmd)  # type: ignore[arg-type]
    assert not result[0].is_qc_excluded
    assert result[0].get_profile_distance_map() == (
        {} if filter_others else {external: 2}
    )
    assert isinstance(result[1], model.FilteredSeqDistance) and result[1].is_qc_excluded
    assert result[1].get_profile_distance_map() == {}
    assert all(row.content == content for row in rows)


def test_retrieve_seq_distances_by_seq_profiles_forwards_user_id() -> None:
    """Forward the authenticated user's ID to the repository."""
    protocol_id = uuid4()
    profile_ids = [uuid4()]
    user_id = uuid4()
    service = _ServiceStub([], profile_ids, protocol_id, user_id)
    cmd = command.RetrieveSeqDistancesBySeqProfilesCommand(
        seq_profile_ids=profile_ids,
        protocol_id=protocol_id,
        user=User(
            id=user_id,
            roles={"user"},
            organization_id=uuid4(),
        ),
    )

    result = seq_service_retrieve_seq_distances_by_seq_profiles(service, cmd)  # type: ignore[arg-type]

    assert result == []


@pytest.mark.parametrize(
    "seq_profile_ids",
    [[], [uuid4(), uuid4()]],
)
def test_retrieve_seq_distances_by_seq_profiles_rejects_invalid_profile_ids(
    seq_profile_ids: list[UUID],
) -> None:
    """Reject empty and duplicate profile selections before dispatch."""
    if len(seq_profile_ids) == 2:
        seq_profile_ids[1] = seq_profile_ids[0]
    with pytest.raises(ValueError):
        command.RetrieveSeqDistancesBySeqProfilesCommand(
            seq_profile_ids=seq_profile_ids,
            protocol_id=uuid4(),
        )
