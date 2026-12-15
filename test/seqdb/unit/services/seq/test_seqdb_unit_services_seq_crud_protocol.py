"""Tests for protocol CRUD validation rules."""

from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.seqdb.domain import exc
from gen_epix.seqdb.domain.enum import (
    ProtocolType,
    SeqDistanceType,
    SeqProfileType,
)
from gen_epix.seqdb.domain.model.seq.protocol import Protocol
from gen_epix.seqdb.services.seq.crud_protocol import (
    _validate_protocol_creation,
    _validate_protocol_updates,
)
from test.util.mock_compat import MagicMock

_COMMIT_HASH = "0123456789abcdef0123456789abcdef01234567"


def _protocol(
    protocol_type: ProtocolType = ProtocolType.ASSEMBLY,
    git_commit_hash: str | None = None,
    protocol_id: UUID | None = None,
    **overrides: Any,
) -> Protocol:
    fields: dict[str, Any] = {
        "id": protocol_id,
        "code": f"protocol-{uuid4()}",
        "protocol_type": protocol_type,
        "git_commit_hash": git_commit_hash,
        "is_integer_distance": None,
        "max_stored_distance": None,
    }
    if protocol_type == ProtocolType.SEQ_PROFILE:
        fields.update(
            seq_profile_type=SeqProfileType.ALLELE,
            locus_set_id=uuid4(),
        )
    elif protocol_type == ProtocolType.SEQ_DISTANCE:
        fields.update(
            seq_distance_type=SeqDistanceType.ALLELE_HAMMING,
            is_integer_distance=True,
            max_stored_distance=100.0,
            locus_set_id=uuid4(),
        )
    elif protocol_type == ProtocolType.SEQ_CLASSIFICATION:
        fields["seq_category_set_id"] = uuid4()
    fields.update(overrides)
    return Protocol(**fields)


def _service(existing_protocols: list[Protocol] | None = None) -> MagicMock:
    service = MagicMock()
    service.repository.crud.return_value = existing_protocols or []
    return service


def test_protocol_creation_rejects_duplicate_hash_in_existing_protocols() -> None:
    """Reject commit hashes already used by the same protocol type."""
    service = _service([_protocol(git_commit_hash=_COMMIT_HASH)])

    with pytest.raises(ValueError, match="already exists"):
        _validate_protocol_creation(
            service, None, [_protocol(git_commit_hash=_COMMIT_HASH)]
        )


def test_protocol_creation_allows_same_hash_for_different_types() -> None:
    """Scope commit-hash uniqueness to protocol type."""
    service = _service([_protocol(git_commit_hash=_COMMIT_HASH)])

    _validate_protocol_creation(
        service,
        None,
        [
            _protocol(
                protocol_type=ProtocolType.SEQUENCING,
                git_commit_hash=_COMMIT_HASH,
            )
        ],
    )


def _allele_protocol(locus_set_id) -> Protocol:
    return Protocol(
        code=f"protocol-{uuid4()}",
        protocol_type=ProtocolType.SEQ_PROFILE,
        seq_profile_type=SeqProfileType.ALLELE,
        locus_set_id=locus_set_id,
        git_commit_hash=_COMMIT_HASH,
    )


def test_protocol_creation_allows_same_commit_on_another_set() -> None:
    """One commit may give a protocol per set its profiles are on."""
    service = _service([_allele_protocol(uuid4())])

    _validate_protocol_creation(service, None, [_allele_protocol(uuid4())])


def test_protocol_creation_rejects_same_commit_on_the_same_set() -> None:
    locus_set_id = uuid4()
    service = _service([_allele_protocol(locus_set_id)])

    with pytest.raises(ValueError, match="already exists"):
        _validate_protocol_creation(service, None, [_allele_protocol(locus_set_id)])


def test_protocol_update_rejects_protocol_type_change() -> None:
    """Keep protocol type immutable for existing records."""
    protocol_id = uuid4()
    service = _service([_protocol(protocol_id=protocol_id)])

    with pytest.raises(exc.ImmutableFieldModificationError) as error:
        _validate_protocol_updates(
            service,
            None,
            [_protocol(ProtocolType.SEQUENCING, protocol_id=protocol_id)],
        )
    assert error.value.code == "0fe6080c"
    assert "immutable field" in error.value.message


@pytest.mark.parametrize(
    "existing_type,updated_type,field_name,existing_value,updated_value,shared",
    [
        (
            ProtocolType.ASSEMBLY,
            ProtocolType.SEQUENCING,
            "protocol_type",
            None,
            None,
            {},
        ),
        (
            ProtocolType.ASSEMBLY,
            ProtocolType.ASSEMBLY,
            "git_commit_hash",
            None,
            _COMMIT_HASH,
            {},
        ),
        (
            ProtocolType.ASSEMBLY,
            ProtocolType.ASSEMBLY,
            "ref_seq_id",
            uuid4(),
            uuid4(),
            {},
        ),
        (
            ProtocolType.SEQ_CLASSIFICATION,
            ProtocolType.SEQ_CLASSIFICATION,
            "seq_category_set_id",
            uuid4(),
            uuid4(),
            {},
        ),
        (
            ProtocolType.SEQ_PROFILE,
            ProtocolType.SEQ_PROFILE,
            "locus_set_id",
            uuid4(),
            uuid4(),
            {"seq_profile_type": SeqProfileType.ALLELE},
        ),
        (
            ProtocolType.SEQ_PROFILE,
            ProtocolType.SEQ_PROFILE,
            "seq_profile_type",
            SeqProfileType.ALLELE,
            SeqProfileType.MLVA,
            {"locus_set_id": uuid4()},
        ),
        (
            ProtocolType.SEQ_DISTANCE,
            ProtocolType.SEQ_DISTANCE,
            "seq_distance_type",
            SeqDistanceType.MLVA_HAMMING,
            SeqDistanceType.MLVA_EUCLIDEAN,
            {"locus_set_id": uuid4()},
        ),
    ],
)
def test_protocol_update_rejects_identity_field_changes(
    existing_type: ProtocolType,
    updated_type: ProtocolType,
    field_name: str,
    existing_value: Any,
    updated_value: Any,
    shared: dict[str, Any],
) -> None:
    """Keep every field used to derive a protocol id immutable."""
    protocol_id = uuid4()
    existing = _protocol(
        existing_type,
        protocol_id=protocol_id,
        **shared,
        **({field_name: existing_value} if field_name != "protocol_type" else {}),
    )
    updated = existing.model_copy(
        update={
            field_name: (
                updated_type if field_name == "protocol_type" else updated_value
            )
        }
    )
    service = _service([existing])

    with pytest.raises(exc.ImmutableFieldModificationError) as error:
        _validate_protocol_updates(service, None, [updated])
    assert field_name in error.value.message
    assert "immutable field" in error.value.message


def test_protocol_update_allows_unchanged_protocol_type() -> None:
    """Allow updates that preserve the existing protocol type."""
    protocol_id = uuid4()
    service = _service([_protocol(protocol_id=protocol_id)])

    _validate_protocol_updates(service, None, [_protocol(protocol_id=protocol_id)])
