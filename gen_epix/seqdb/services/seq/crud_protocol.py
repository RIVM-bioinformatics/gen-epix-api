"""Implement seqdb CRUD service operations for services.seq.crud_protocol."""

from uuid import UUID

from gen_epix.fastapp import CrudOperation
from gen_epix.filter.string_set import StringSetFilter
from gen_epix.seqdb.domain import command, exc, model
from gen_epix.seqdb.domain.service import BaseSeqService


def seq_service_crud_protocol(
    self: BaseSeqService, cmd: command.ProtocolCrudCommand
) -> (
    list[model.Protocol] | model.Protocol | list[UUID] | UUID | list[bool] | bool | None
):
    """Handle CRUD operations for protocol entities.

    Args:
        self: Sequence service executing the command.
        cmd: Typed protocol CRUD command.

    Returns:
        The action-specific protocol result.

    Raises:
        ValueError: A create duplicates a protocol identity.
        ImmutableFieldModificationError: An update changes an identity field.
    """
    user_id = cmd.user.id if cmd.user else None
    protocols: list[model.Protocol] = cmd.get_objs()  # type: ignore[assignment]
    if cmd.is_create():
        _validate_protocol_creation(self, user_id, protocols)
    elif cmd.is_update():
        _validate_protocol_updates(self, user_id, protocols)
    elif cmd.is_delete():
        # verify if foreign key constraint would be violated (enforced by SQL, not by DICT)
        # TODO: Does this require a specific check? SARepository already has UniqueConstraintViolationError handling??
        pass

    return self.crud(cmd)  # type: ignore[return-value]


def _validate_protocol_creation(
    service: BaseSeqService, user_id: UUID | None, protocols: list[model.Protocol]
) -> None:
    """Reject a second protocol of the same natural key.

    There are 2 types of natural keys for protocols: those with a commit hash and those without.
    The natural key of a protocol is defined by its commit hash, protocol type,
    and the entities (sequence category set, ref seq or locus set) it must be
    associated with depending on the protocol type. If no commit hash is present,
    the natural key is derived from the protocol type and associated entities only.
    One commit may give several protocols of one type, one per set its results are
    expressed against (see docs/02c-Protocols.md), but not two for the same set.
    """
    commit_hashes = {
        protocol.git_commit_hash
        for protocol in protocols
        if protocol.git_commit_hash is not None
    }
    if not commit_hashes:
        return
    with service.repository.uow() as uow:
        existing_protocols: list[model.Protocol] = service.repository.crud(
            uow,
            user_id,
            model.Protocol,
            CrudOperation.READ_ALL,
            filter=StringSetFilter(
                key="git_commit_hash", members=frozenset(commit_hashes)
            ),
        )
    seen: set[tuple[object, ...]] = set()
    for protocol in existing_protocols + protocols:
        if protocol.git_commit_hash is None:
            continue
        identifier = tuple(
            getattr(protocol, field_name)
            for field_name in model.Protocol.COMMIT_KEY_FIELD_NAMES
        )
        if identifier in seen:
            raise ValueError(
                f"Protocol with protocol_type {protocol.protocol_type}, git_commit_hash "
                f"{protocol.git_commit_hash}, ref_seq_id {protocol.ref_seq_id}, "
                f"seq_category_set_id {protocol.seq_category_set_id} and locus_set_id "
                f"{protocol.locus_set_id} already exists, cannot create another"
            )
        seen.add(identifier)


def _validate_protocol_updates(
    service: BaseSeqService, user_id: UUID | None, protocols: list[model.Protocol]
) -> None:
    """Reject updates that change any field used to derive the protocol id."""
    protocol_ids: set[UUID] = {protocol.id for protocol in protocols if protocol.id}
    with service.repository.uow() as uow:
        existing_protocols: list[model.Protocol] = service.repository.crud(
            uow,
            user_id,
            model.Protocol,
            CrudOperation.READ_SOME,
            obj_ids=protocol_ids,
        )
    existing_protocol_map: dict[UUID, model.Protocol] = {
        protocol.id: protocol
        for protocol in existing_protocols
        if protocol.id is not None
    }
    for protocol in protocols:
        protocol_id = protocol.id
        if protocol_id is None or protocol_id not in existing_protocol_map:
            continue
        existing_protocol = existing_protocol_map[protocol_id]
        for field_name in model.Protocol.ID_FIELD_NAMES:
            if getattr(protocol, field_name) != getattr(existing_protocol, field_name):
                raise exc.ImmutableFieldModificationError(
                    "0fe6080c",
                    f"Cannot update {field_name} for Protocol {protocol_id}: "
                    "immutable field",
                    ids=[protocol_id],
                )
