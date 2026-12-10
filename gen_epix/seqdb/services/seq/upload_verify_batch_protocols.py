"""Implement seqdb sequence service behavior for services.seq.upload_verify_batch_protocols.

A sample batch may register new commit-derived protocols of known pipelines (see
UploadSamplesCommand). The upload creates them without the protocol CRUD permission,
so this module decides which ones it accepts. Accepted protocols are kept as pending
link objects of the uploader, so that the rest of the verification resolves them as if
they were stored, until the upsert creates them.
"""

from collections import Counter
from collections.abc import Iterable
from typing import Any, cast
from uuid import UUID

from gen_epix import fastapp
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.services import BatchUploader
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.filter import (
    CompositeFilter,
    ContainsStringFilter,
    LogicalOperator,
    StringSetFilter,
    UuidSetFilter,
)
from gen_epix.seqdb.domain import command, model

# Fields that must be equal for a stored protocol to be the same as a batch protocol.
# The git_repository_uri only describes a protocol: a renamed repository keeps its
# protocols.
_SAME_PROTOCOL_FIELD_NAMES: tuple[str, ...] = (
    "id",
    "code",
    *model.Protocol.ID_FIELD_NAMES,
)
# The set model of each set id field of a protocol
_SET_MODEL_CLASSES: dict[str, type[model.Model]] = {
    "locus_set_id": model.LocusSet,
    "seq_category_set_id": model.SeqCategorySet,
    "ref_seq_id": model.RefSeq,
}


def _verify_batch_protocols(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: fastapp.BaseUnitOfWork,
) -> bool:
    """Verify the batch protocols and keep the accepted new ones as pending.

    The set codes of the batch protocols are resolved to set ids first. A batch protocol
    that is already stored as the same protocol is skipped. Any other match with a stored
    protocol, by id, by code or by protocol type, commit and set, is a conflict. A new protocol needs a stored anchor of
    the same pipeline and set. Unknown set codes, conflicts and missing anchors are
    batch-level errors. See docs/02b-Batch-Upload.md for where the pending protocols are
    used, and docs/02c-Protocols.md for the rules.

    Args:
        self: Batch uploader whose pending link objects receive the accepted protocols.
        cmd: Upload command holding the batch protocols.
        batch_result: Batch result that receives the batch-level errors and infos.
        uow: Active persistence unit of work.

    Returns:
        Whether every batch protocol is either already stored or accepted.
    """
    protocols = cmd.sample_batch.protocols or []
    if not protocols:
        return True
    user_id = cmd.user.id if cmd.user else None

    if not _resolve_set_codes(self, uow, user_id, protocols, batch_result):
        return False
    stored_protocols = _read_matching_protocols(self, uow, user_id, protocols)
    success = True
    new_protocols: list[model.ProtocolForUpload] = []
    for protocol in protocols:
        matches = [x for x in stored_protocols if _is_match(x, protocol)]
        if not matches:
            new_protocols.append(protocol)
            continue
        conflicts = [x for x in matches if not _is_same_protocol(x, protocol)]
        if conflicts:
            success = False
            for conflict in conflicts:
                batch_result.add_error(
                    code="963202a5",
                    message=f"Batch protocol {_describe(protocol)} conflicts with "
                    f"stored protocol {_describe(conflict)}",
                )
            continue
        batch_result.add_info(
            code="0f91a012",
            message=f"Batch protocol {_describe(protocol)} is already stored, skipped",
        )

    success &= _verify_new_protocols_unique(new_protocols, batch_result)
    success &= _verify_anchors(self, uow, user_id, new_protocols, batch_result)
    if not success:
        return False

    unreferenced_codes = {x.code for x in cmd.sample_batch.get_unreferenced_protocols()}
    for protocol in new_protocols:
        if protocol.code in unreferenced_codes:
            batch_result.add_info(
                code="d4278ece",
                message=f"Batch protocol {_describe(protocol)} is not referenced by "
                "any sample data, created nonetheless",
            )
    self.pending_link_objs[model.Protocol] = list(new_protocols)
    return True


def _read_protocols(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    ids: Iterable[UUID],
) -> list[model.Protocol]:
    """Return the stored protocols with these ids, plus the batch's pending ones.

    A pending protocol is not stored yet, and reading a missing id raises, so pending
    ids are never passed to the repository.

    Args:
        self: Batch uploader holding the pending protocols.
        uow: Active persistence unit of work.
        user_id: Id of the user on whose behalf the protocols are read.
        ids: Ids of the protocols to return.

    Returns:
        The protocols with these ids, stored ones first.
    """
    pending_protocols = cast(
        list[model.ProtocolForUpload], self.pending_link_objs.get(model.Protocol, [])
    )
    pending_protocol_map: dict[UUID, model.Protocol] = {
        x.id: x for x in pending_protocols
    }
    ids = set(ids)
    stored_ids = ids - pending_protocol_map.keys()
    protocols: list[model.Protocol] = []
    if stored_ids:
        protocols = self.service.repository.crud(  # type: ignore[assignment]
            uow,
            user_id,
            model.Protocol,
            CrudOperation.READ_SOME,
            obj_ids=list(stored_ids),
        )
    return protocols + [
        pending_protocol_map[x] for x in ids if x in pending_protocol_map
    ]


def _resolve_set_codes(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    protocols: list[model.ProtocolForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Fill in the set id of each batch protocol from its set code.

    A set code that is not stored, or a given set id that is not the id of the set with
    that code, is a batch-level error.

    Returns:
        Whether every set code was resolved.
    """
    success = True
    for set_id_field, set_model_class in _SET_MODEL_CLASSES.items():
        set_code_field = model.ProtocolForUpload.SET_CODE_FIELDS[set_id_field]
        codes = {
            cast(str, getattr(x, set_code_field))
            for x in protocols
            if getattr(x, set_code_field)
        }
        if not codes:
            continue
        code_id_map: dict[str, UUID] = {
            row[1]: row[0]
            for row in self.service.repository.read_fields(
                uow,
                user_id,
                set_model_class,
                ["id", "code"],
                filter=StringSetFilter(key="code", members=frozenset(codes)),
            )
        }
        for protocol in protocols:
            set_code = getattr(protocol, set_code_field)
            if not set_code:
                continue
            set_id = code_id_map.get(set_code)
            given_set_id = getattr(protocol, set_id_field)
            if set_id is None or given_set_id not in (None, NULL_ID, set_id):
                success = False
                batch_result.add_error(
                    code="b318eb37",
                    message=f"Batch protocol {_describe(protocol)} has "
                    f"{set_code_field} {set_code}, which is not a stored "
                    f"{set_model_class.__name__}"
                    + ("" if set_id is None else f" with id {given_set_id}"),
                )
                continue
            setattr(protocol, set_id_field, set_id)
    if not success:
        return False
    return _derive_and_validate_protocol_ids(protocols, batch_result)


def _derive_and_validate_protocol_ids(
    protocols: list[model.ProtocolForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Derive unresolved ids and reject supplied ids that do not match."""
    success = True
    for protocol in protocols:
        derived_id = protocol.get_derived_id()
        if protocol.id == NULL_ID:
            protocol.id = derived_id
        elif protocol.id != derived_id:
            success = False
            batch_result.add_error(
                code="963202a5",
                message=f"Batch protocol {_describe(protocol)} has id "
                f"{protocol.id}, but its identity fields derive id {derived_id}",
            )
    return success


def _read_matching_protocols(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    protocols: list[model.ProtocolForUpload],
) -> list[model.Protocol]:
    """Read the stored protocols that may match a batch protocol.

    These are the ones with the id, the code or the git_commit_hash of a batch protocol.
    """
    query_filter = CompositeFilter(
        operator=LogicalOperator.OR,
        filters=[
            UuidSetFilter(key="id", members=frozenset(x.id for x in protocols)),
            StringSetFilter(key="code", members=frozenset(x.code for x in protocols)),
            StringSetFilter(
                key="git_commit_hash",
                members=frozenset(cast(str, x.git_commit_hash) for x in protocols),
            ),
        ],
    )
    stored_protocols: list[model.Protocol] = self.service.repository.crud(  # type: ignore[assignment]
        uow,
        user_id,
        model.Protocol,
        CrudOperation.READ_ALL,
        filter=query_filter,
    )
    return stored_protocols


def _verify_new_protocols_unique(
    new_protocols: list[model.ProtocolForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Reject new batch protocols that share their code or their identity fields."""
    code_counts = Counter(x.code for x in new_protocols)
    key_counts = Counter(_get_commit_key(x) for x in new_protocols)
    success = True
    for protocol in new_protocols:
        if code_counts[protocol.code] > 1 or key_counts[_get_commit_key(protocol)] > 1:
            success = False
            batch_result.add_error(
                code="963202a5",
                message=f"Batch protocol {_describe(protocol)} conflicts with another "
                "batch protocol with the same code or identity fields",
            )
    return success


def _verify_anchors(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    new_protocols: list[model.ProtocolForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Require a stored protocol of the same pipeline and set for each new protocol."""
    if not new_protocols:
        return True
    candidates: list[model.Protocol] = self.service.repository.crud(  # type: ignore[assignment]
        uow,
        user_id,
        model.Protocol,
        CrudOperation.READ_ALL,
        filter=CompositeFilter(
            operator=LogicalOperator.OR,
            filters=[
                ContainsStringFilter(key="code", value=x)
                for x in sorted({_get_pipeline_part(y.code) for y in new_protocols})
            ],
        ),
    )
    success = True
    for protocol in new_protocols:
        if any(_is_anchor(x, protocol) for x in candidates):
            continue
        success = False
        batch_result.add_error(
            code="97f7a4af",
            message=f"Batch protocol {_describe(protocol)} has no stored protocol of "
            "the same pipeline and set: same pipeline code, protocol_type, "
            "seq_profile_type, ref_seq_id, seq_category_set_id and locus_set_id, with a "
            "git_commit_hash. A new pipeline or set must be added as reference data "
            "first",
        )
    return success


def _is_match(stored_protocol: model.Protocol, protocol: model.Protocol) -> bool:
    """Return whether a stored protocol matches a batch protocol.

    It matches by id, by code, or by commit key (protocol type, commit and set).
    """
    return (
        stored_protocol.id == protocol.id
        or stored_protocol.code == protocol.code
        or _get_commit_key(stored_protocol) == _get_commit_key(protocol)
    )


def _get_commit_key(protocol: model.Protocol) -> tuple[Any, ...]:
    """Return the fields that identify a protocol of a commit."""
    return tuple(
        getattr(protocol, field_name)
        for field_name in model.Protocol.COMMIT_KEY_FIELD_NAMES
    )


def _is_same_protocol(stored_protocol: model.Protocol, protocol: Any) -> bool:
    """Return whether a stored protocol is the same protocol as a batch protocol."""
    return all(
        getattr(stored_protocol, x) == getattr(protocol, x)
        for x in _SAME_PROTOCOL_FIELD_NAMES
    )


def _is_anchor(stored_protocol: model.Protocol, protocol: Any) -> bool:
    """Return whether a stored protocol is of the same pipeline and set as a batch one."""
    return (
        stored_protocol.git_commit_hash is not None
        and _get_pipeline_code(stored_protocol.code)
        == _get_pipeline_code(protocol.code)
        and all(
            getattr(stored_protocol, x) == getattr(protocol, x)
            for x in model.Protocol.ANCHOR_FIELD_NAMES
        )
    )


def _get_pipeline_code(code: str) -> str:
    """Return the pipeline code of a protocol code: the part up to its first dot."""
    return code.partition(".")[0]


def _get_pipeline_part(code: str) -> str:
    """Return the pipeline code and protocol type of a derived code, with a dot after."""
    pipeline_code, protocol_type, _, _ = model.Protocol.split_code(code)
    return f"{pipeline_code}.{protocol_type.name}."


def _describe(protocol: model.Protocol) -> str:
    """Return a short description of a protocol for messages."""
    return (
        f"{protocol.code} (id {protocol.id}, protocol_type "
        f"{protocol.protocol_type.name}, git_commit_hash {protocol.git_commit_hash})"
    )
