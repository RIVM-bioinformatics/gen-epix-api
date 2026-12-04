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
from gen_epix.commondb.services import BatchUploader
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.filter import (
    CompositeFilter,
    LogicalOperator,
    StringSetFilter,
    UuidSetFilter,
)
from gen_epix.seqdb.domain import command, model

# Fields that must be equal for a stored protocol to be the same as a batch protocol
_SAME_PROTOCOL_FIELD_NAMES: tuple[str, ...] = (
    "id",
    "code",
    "protocol_type",
    "git_repository_uri",
    "git_commit_hash",
    "ref_seq_id",
    "seq_category_set_id",
    "locus_set_id",
    "seq_profile_type",
)
# Fields that must be equal for a stored protocol to be of the same pipeline (the
# anchor of a batch protocol), on top of the code prefix
_SAME_PIPELINE_FIELD_NAMES: tuple[str, ...] = (
    "git_repository_uri",
    "protocol_type",
    "ref_seq_id",
    "seq_category_set_id",
    "locus_set_id",
    "seq_profile_type",
)


def _verify_batch_protocols(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: fastapp.BaseUnitOfWork,
) -> bool:
    """Verify the batch protocols and keep the accepted new ones as pending.

    A batch protocol that is already stored as the same protocol is skipped. Any other
    match with a stored protocol, by id, by code or by protocol type and git commit
    hash, is a conflict. A new protocol needs a stored anchor of the same pipeline.
    Conflicts and missing anchors are batch-level errors. See
    docs/02b-Batch-Upload.md for where the pending protocols are used.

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


def _read_matching_protocols(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    protocols: list[model.ProtocolForUpload],
) -> list[model.Protocol]:
    """Read the stored protocols that match any batch protocol by id, code or hash."""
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
    """Reject new batch protocols that share their protocol type and git commit hash.

    The protocol CRUD service rejects such a pair on create, so the upload does too.
    """
    counts = Counter((x.protocol_type, x.git_commit_hash) for x in new_protocols)
    success = True
    for protocol in new_protocols:
        if counts[(protocol.protocol_type, protocol.git_commit_hash)] > 1:
            success = False
            batch_result.add_error(
                code="963202a5",
                message=f"Batch protocol {_describe(protocol)} conflicts with another "
                "batch protocol of the same protocol_type and git_commit_hash",
            )
    return success


def _verify_anchors(
    self: BatchUploader,
    uow: fastapp.BaseUnitOfWork,
    user_id: UUID | None,
    new_protocols: list[model.ProtocolForUpload],
    batch_result: model.SampleBatchUploadResult,
) -> bool:
    """Require a stored protocol of the same pipeline for each new batch protocol."""
    if not new_protocols:
        return True
    candidates: list[model.Protocol] = self.service.repository.crud(  # type: ignore[assignment]
        uow,
        user_id,
        model.Protocol,
        CrudOperation.READ_ALL,
        filter=StringSetFilter(
            key="git_repository_uri",
            members=frozenset(cast(str, x.git_repository_uri) for x in new_protocols),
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
            "the same pipeline: same git_repository_uri, protocol_type, code prefix, "
            "ref_seq_id, seq_category_set_id, locus_set_id and seq_profile_type, with "
            "a git_commit_hash. A new pipeline must be added as reference data first",
        )
    return success


def _is_match(stored_protocol: model.Protocol, protocol: model.Protocol) -> bool:
    """Return whether a stored protocol matches by id, code, or type and commit."""
    return (
        stored_protocol.id == protocol.id
        or stored_protocol.code == protocol.code
        or (
            stored_protocol.protocol_type == protocol.protocol_type
            and stored_protocol.git_commit_hash == protocol.git_commit_hash
        )
    )


def _is_same_protocol(stored_protocol: model.Protocol, protocol: Any) -> bool:
    """Return whether a stored protocol is the same protocol as a batch protocol."""
    return all(
        getattr(stored_protocol, x) == getattr(protocol, x)
        for x in _SAME_PROTOCOL_FIELD_NAMES
    )


def _is_anchor(stored_protocol: model.Protocol, protocol: Any) -> bool:
    """Return whether a stored protocol is of the same pipeline as a batch protocol."""
    return (
        stored_protocol.git_commit_hash is not None
        and _get_code_prefix(stored_protocol.code) == _get_code_prefix(protocol.code)
        and all(
            getattr(stored_protocol, x) == getattr(protocol, x)
            for x in _SAME_PIPELINE_FIELD_NAMES
        )
    )


def _get_code_prefix(code: str) -> str:
    """Return the code up to its last dot, the part shared by a pipeline's commits."""
    return code.rpartition(".")[0]


def _describe(protocol: model.Protocol) -> str:
    """Return a short description of a protocol for messages."""
    return (
        f"{protocol.code} (id {protocol.id}, protocol_type "
        f"{protocol.protocol_type.name}, git_commit_hash {protocol.git_commit_hash})"
    )
