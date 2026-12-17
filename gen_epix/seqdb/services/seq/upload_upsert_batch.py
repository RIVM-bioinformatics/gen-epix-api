"""Implement seqdb sequence service behavior for services.seq.upload_upsert_batch."""

from typing import cast
from uuid import UUID

from gen_epix.commondb.domain.enum import UploadAction
from gen_epix.commondb.services import BatchUploader
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.exc import ConcurrentModificationError
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import UuidSetFilter
from gen_epix.seqdb.domain import command, model
from gen_epix.seqdb.services.seq.upload_verify_batch_protocols import (
    _describe,
    _is_same_protocol,
)


def _create_sample_refdata(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: BaseUnitOfWork,
) -> bool:
    """Upsert reference data as part of creating or updating the sample data."""
    user_id = cmd.user.id if cmd.user else None

    # Add any new protocols and categories first: they are reference data of the
    # sample data
    if not _create_batch_protocols(self, cmd, batch_result, uow):
        return False
    if not _create_batch_seq_categories(self, cmd, batch_result, uow):
        return False

    # Add any new alleles. Alleles are content-addressed and immutable, so
    # UPSERT_SOME is safe for both UPDATE and SKIP (re-writing identical data is
    # a no-op). Only ERROR mode keeps the strict CREATE_SOME that rejects duplicates.
    alleles = cmd.sample_batch.alleles
    if alleles:
        allele_operation = (
            CrudOperation.CREATE_SOME
            if cmd.on_exists == UploadAction.ERROR
            else CrudOperation.UPSERT_SOME
        )
        self.service.repository.crud(
            uow,
            user_id,
            model.Allele,
            allele_operation,
            objs=alleles,
        )
    return True


def _create_batch_protocols(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: BaseUnitOfWork,
) -> bool:
    """Create the batch protocols that verification accepted as new.

    A parallel upload may have created some of them since verification; those are
    skipped if they are the same protocol, and are a batch-level error otherwise, since
    the sample data was verified against the pending protocol. Protocols are only ever
    created, never upserted: an upsert would overwrite fields that reference data has
    filled in since, such as the description.

    Returns:
        Whether every pending protocol is now stored as the same protocol.
    """
    pending_protocols = cast(
        list[model.ProtocolForUpload], self.pending_link_objs.get(model.Protocol, [])
    )
    if not pending_protocols:
        return True
    user_id = cmd.user.id if cmd.user else None
    stored_protocols: list[model.Protocol] = self.service.repository.crud(  # type: ignore[assignment]
        uow,
        user_id,
        model.Protocol,
        CrudOperation.READ_ALL,
        filter=UuidSetFilter(
            key="id",
            members=frozenset(x.id for x in pending_protocols),
        ),
    )
    stored_protocol_map = {x.id: x for x in stored_protocols}
    success = True
    for protocol in pending_protocols:
        stored_protocol = stored_protocol_map.get(protocol.id)
        if stored_protocol and not _is_same_protocol(stored_protocol, protocol):
            success = False
            batch_result.add_error(
                code="963202a5",
                message=f"Batch protocol {_describe(protocol)} conflicts with "
                f"stored protocol {_describe(stored_protocol)}, created by a parallel "
                "upload",
            )
    if not success:
        return False
    new_protocols = [
        x.to_protocol() for x in pending_protocols if x.id not in stored_protocol_map
    ]
    if new_protocols:
        self.service.repository.crud(
            uow,
            user_id,
            model.Protocol,
            CrudOperation.CREATE_SOME,
            objs=new_protocols,
        )
    batch_result.add_info(
        code="a04e0236",
        message=f"{len(new_protocols)} protocol(s) created",
    )
    return True


def _create_batch_seq_categories(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: BaseUnitOfWork,
) -> bool:
    """Create the batch categories that verification accepted as new, each with a warning.

    A parallel upload may have created some of them since verification. Their ids are
    derived from set and code, so a stored category with the same id is the same
    category and is skipped. Categories are only ever created, never upserted, so that
    a name that reference data has set since is kept.

    Returns:
        Always True: a category that is stored meanwhile is not a conflict.
    """
    pending_categories = cast(
        list[model.SeqCategory], self.pending_link_objs.get(model.SeqCategory, [])
    )
    if not pending_categories:
        return True
    user_id = cmd.user.id if cmd.user else None
    stored_ids = {
        row[0]
        for row in self.service.repository.read_fields(
            uow,
            user_id,
            model.SeqCategory,
            ["id"],
            filter=UuidSetFilter(
                key="id",
                members=frozenset(cast(UUID, x.id) for x in pending_categories),
            ),
        )
    }
    new_categories = [x for x in pending_categories if x.id not in stored_ids]
    if new_categories:
        self.service.repository.crud(
            uow,
            user_id,
            model.SeqCategory,
            CrudOperation.CREATE_SOME,
            objs=new_categories,
        )
    for seq_category in new_categories:
        batch_result.add_warning(
            code="391d12ff",
            message=f"Seq category {seq_category.code} (name {seq_category.name!r}, "
            f"id {seq_category.id}) created in seq category set "
            f"{seq_category.seq_category_set_id}",
        )
    return True


def _update_profile_distances(
    self: BatchUploader,
    cmd: command.UploadSamplesCommand,
    batch_result: model.SampleBatchUploadResult,
    uow: BaseUnitOfWork,
) -> bool:
    """
    Update distances for any profiles that are affected by the sample batch upload.

    The ForUpload objects in cmd do not carry the IDs assigned during storage.
    Those IDs are available in the UploadResult entries of batch_result, which are in
    the same positional order as the upload objects.  We zip the two to patch the
    correct ID onto each profile before dispatching the distance command.
    """
    if not cmd.calculate_distances:
        return True
    success = True
    user = cmd.user if cmd.user else None
    seq_profiles: list[model.SeqProfileForUpload] = []

    # Collect only profiles that were actually written (created or updated).
    # batch_result.samples is positionally aligned with cmd.sample_batch.samples.
    for sample_for_upload, sample_result in zip(
        cmd.sample_batch.samples, batch_result.samples
    ):
        for seq_profile, seq_profile_result in zip(
            sample_for_upload.seq_profiles or [], sample_result.seq_profiles or []
        ):
            if seq_profile_result.status not in (EtlStatus.CREATED, EtlStatus.UPDATED):
                continue
            seq_profiles.append(
                seq_profile.model_copy(update={"id": seq_profile_result.id})
            )

    if not seq_profiles:
        return success

    try:
        calculate_seq_distance_result: list[model.CalculateSeqDistancesEtlResult] = (
            self.service.app.handle(
                command.CalculateSeqDistancesForNewProfilesCommand(
                    user=user,
                    # TODO: the models current being passed here are ForUpload models rather than regular models. They should be converted first.
                    seq_profiles=seq_profiles,
                    seq_distance_last_modified_at=(cmd.seq_distance_last_modified_at),
                    existing_chunk_size=cmd.existing_chunk_size,
                    use_numpy_allele_distance=cmd.use_numpy_allele_distance,
                )
            )
        )
        batch_result.seq_distances = calculate_seq_distance_result
    except ConcurrentModificationError as e:
        batch_result.add_warning(
            "b3e1f49a",
            f"Seq distance calculation skipped due to concurrent modification: {e}. "
            "Re-run UpdateSeqDistancesCommand to recalculate.",
        )

    return success
