"""Verify and persist case batches and their linked seqdb samples.

The module exposes :class:`CaseBatchUploader` and the case upload service handler.
They coordinate case validation, ABAC filtering, case persistence, and read-set and
sequence uploads while updating command and result models in place.
"""

from collections import defaultdict
from hashlib import sha256
from typing import Any, cast
from uuid import UUID

import gen_epix.casedb.domain.command as command
import gen_epix.casedb.domain.model as model
import gen_epix.seqdb.domain.command as seqdb_command
import gen_epix.seqdb.domain.model as seqdb_model
from gen_epix.casedb.domain import enum, exc
from gen_epix.casedb.services.case.base import BaseCaseService
from gen_epix.casedb.services.case.case_validator import CaseValidator
from gen_epix.commondb.domain.command.base import UploadBatchCommandMixin
from gen_epix.commondb.domain.enum import DataIssueType, RoleSet
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.model.organization import IdentifierForUpload
from gen_epix.commondb.domain.model.upload import BaseBatchUploadResult
from gen_epix.commondb.services.trace import add_traces_in_uow
from gen_epix.commondb.services.upload import BatchUploader
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.fastapp.service import BaseService
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter.uuid_set import UuidSetFilter

_INVALID_COMMAND_TYPE = "Invalid command type"
_INVALID_RETURN_VALUE_TYPE = "Invalid return value type"
_INCONSISTENT_SAMPLE_ID_MAPPING_CODE = "81bd9ed7"


class CaseBatchUploader(BatchUploader):
    """Encapsulates verification and persistence of case upload batches.

    The uploader collaborates with the case repository and seqdb command handlers.
    Verification and upsert mutate uploaded case models and batch results in place.
    Case and seqdb operations do not form one cross-domain atomic transaction.

    Attributes:
        service: Case service used for repositories, dispatch, and access metadata.
    """

    def __init__(self, service: BaseService) -> None:
        """Initialize a case batch uploader for a case service.

        Args:
            service: Service used to handle case uploads.

        Raises:
            InvalidArgumentsError: If ``service`` is not a case service.
        """
        super().__init__(
            command.UploadCasesCommand,
            model.STORED_MODEL_FIELD_PROPS,  # type: ignore[arg-type]
            service,
        )
        if not isinstance(service, BaseCaseService):
            raise exc.InvalidArgumentsError("915489e8", "Invalid service type")
        self.service: BaseCaseService = service

    # def verify_user_rights(self, cmd: UploadBatchCommandMixin) -> None:
    #     """Verify command type and RBAC rights for uploading cases.

    #     ABAC rights are not verified here since this requires knowing per case whether
    #     it already exists in the database and what data collection(s) it belongs to,
    #     which is only determined during batch verification. ABAC rights are therefore
    #     verified during batch verification.

    #     Args:
    #         cmd: Batch command to authorize.

    #     Raises:
    #         InvalidArgumentsError: If ``cmd`` is not an upload-cases command.
    #         UnauthorizedAuthError: If the user lacks a case-data role.
    #     """
    #     # Verify command type
    #     if not isinstance(cmd, command.UploadCasesCommand):
    #         raise exc.InvalidArgumentsError("510ea98a", _INVALID_COMMAND_TYPE)

    #     # Verify user has at least one role that may manipulate case data
    #     if cmd.user is not None and not cmd.user.roles.intersection(
    #         self.service.role_set_map[RoleSet.GE_ORG_USER]
    #     ):
    #         raise exc.UnauthorizedAuthError(
    #             "d8c05dc7",
    #             f"User {None if cmd.user is None else cmd.user.id} is not allowed to manipulate case data",
    #         )

    def verify_batch(
        self,
        cmd: UploadBatchCommandMixin,
        batch_result: BaseBatchUploadResult,
        uow: BaseUnitOfWork,
    ) -> bool:
        """Verify cases, case content, read sets, sequences, and ABAC rights.

        Verification mutates ``cmd`` and ``batch_result`` in place with resolved IDs,
        defaults, normalized content, derived values, and validation issues.

        Args:
            cmd: Case batch command to verify.
            batch_result: Batch result to update with verification outcomes.
            uow: Active case repository unit of work.

        Returns:
            Whether all verification stages succeeded.

        Raises:
            InvalidArgumentsError: If the command or result has the wrong type.
        """
        if not isinstance(cmd, command.UploadCasesCommand):
            raise exc.InvalidArgumentsError("92bef72e", _INVALID_COMMAND_TYPE)
        if not isinstance(batch_result, model.CaseBatchUploadResult):
            raise exc.InvalidArgumentsError("42b47de6", _INVALID_RETURN_VALUE_TYPE)
        success = True

        # Verify samples via seqdb service
        success &= self.upload_samples(cmd, batch_result, True)

        # Verify generic aspects. This will fill in any case IDs based on external
        # identifiers. The case IDs are needed for case content validation when the
        # case is being updated, since the merged content is validated and the IDs
        # are needed to retrieve the cases.
        success &= super().verify_batch(cmd, batch_result, uow)

        # Set default created_in_data_collection_id where relevant
        success &= self._set_default_created_in_data_collection_id(cmd, batch_result)

        # Verify ABAC rights
        success &= self._verify_abac_rights(cmd, batch_result, uow)

        # Verify case content. Derived values and data issues are also added in the
        # form of ValidatedCaseForUpload objects in the result.
        success &= self._verify_case_content(cmd, batch_result)

        return success

    def mark_rolled_back(self, batch_result: BaseBatchUploadResult) -> None:
        """Mark the case results after the case unit of work was rolled back.

        Only the cases and their identifiers are marked. The read sets and seqs
        are stored by SEQDB in its own transaction, which the rollback does not
        undo, so their results stay as they are.

        Args:
            batch_result: The case batch result, after the rollback.
        """
        for case_result in batch_result.get_parent_results():
            case_result.mark_rolled_back(include_children=False)

    def upsert_batch(
        self,
        cmd: UploadBatchCommandMixin,
        batch_result: BaseBatchUploadResult,
        uow: BaseUnitOfWork,
    ) -> bool:
        """Upsert cases and then their linked read sets and sequences.

        The method mutates shared case objects in ``cmd`` and statuses and identifiers
        in ``batch_result``. Case persistence uses ``uow``; sample persistence is
        dispatched separately to seqdb and is not atomic with the case transaction.

        Args:
            cmd: Verified case batch command to persist.
            batch_result: Batch result to update during persistence.
            uow: Active case repository unit of work.

        Returns:
            Whether all attempted case and sample upserts succeeded.

        Raises:
            InvalidArgumentsError: If the command or result has the wrong type.
        """
        if not isinstance(cmd, command.UploadCasesCommand):
            raise exc.InvalidArgumentsError("0935eb52", _INVALID_COMMAND_TYPE)
        if not isinstance(batch_result, model.CaseBatchUploadResult):
            raise exc.InvalidArgumentsError("078d4af1", _INVALID_RETURN_VALUE_TYPE)
        success = True

        cases_only_cmd, cases_for_validation = self._prepare_cases_only_command(
            cmd, batch_result
        )

        # Merge case content with that already in the database for updates, and
        # validate the merged content again so that there are no inconsistencies
        if cases_for_validation:
            # Get content of existing cases, keyed by case id to avoid relying on
            # result ordering from the DB.
            case_ids: list[UUID] = [
                x.id
                for x in cases_for_validation  # type: ignore[misc]
            ]
            existing_content_by_id: dict[UUID, dict] = {
                row[0]: {
                    x if isinstance(x, UUID) else UUID(x): y for x, y in row[1].items()
                }
                for row in self.service.repository.read_fields(
                    uow,
                    None if cmd.user is None else cmd.user.id,
                    model.Case,
                    ["id", "content"],
                    filter=UuidSetFilter(key="id", members=frozenset(case_ids)),
                )
                if row[1] is not None
            }
            self._validate_merged_content(cmd, batch_result, existing_content_by_id)

        # Use the general parent method for upserting the cases
        is_pending_before_cases_only_upsert = [
            x.status == EtlStatus.PENDING for x in batch_result.cases
        ]
        success &= super().upsert_batch(cases_only_cmd, batch_result, uow)

        return self._upsert_samples_after_cases(
            cmd,
            cases_only_cmd,
            batch_result,
            uow,
            success,
            is_pending_before_cases_only_upsert,
        )

    def _prepare_cases_only_command(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> tuple[command.UploadCasesCommand, list[model.Case]]:
        """Copy the case command and apply verified case content in place."""
        # Create new command with only cases and content updated during verification
        cases_only_cmd = cmd.model_copy()
        cases_only_cmd.case_batch = cmd.case_batch.model_copy()
        cases_only_cmd.case_batch.cases = [
            case_for_upload.model_copy() for case_for_upload in cmd.case_batch.cases
        ]
        cases_for_validation: list[model.Case] = []
        for index, (case_for_upload, case_result) in enumerate(
            zip(cases_only_cmd.case_batch.cases, batch_result.cases)
        ):
            # Create a new case for upload without any read sets or seqs, and with
            # updated case content equal to the validated content from the verification
            # step. This is a shallow copy so that the case contained in both the
            # original and the new case for upload is the shared.
            new_case_for_upload = case_for_upload.model_copy(deep=False)
            new_case_for_upload.read_sets = None
            new_case_for_upload.seqs = None
            cases_only_cmd.case_batch.cases[index] = new_case_for_upload
            case = new_case_for_upload.case
            if case is None:
                continue
            if case.content != case_result.validated_content:
                # Set case content to validated content. Since the case is a reference
                # shared with the original cmd, it will be updated there as well
                case.content = case_result.validated_content
            if case_result.is_new and case.content:
                # For creates, None has no deletion semantics and must never be
                # persisted as content value.
                case.content = {
                    key: value
                    for key, value in case.content.items()
                    if value is not None
                }
            if (
                not self.is_null(case.id)
                and case.content
                and case_result.status == EtlStatus.PENDING
            ):
                # Case and its content will be updated and has to be validated
                # again. A case that is not PENDING (e.g. it failed verification
                # with fail_batch_on_item_error=False) is not written, so its
                # stored content is not read.
                cases_for_validation.append(case)
        return cases_only_cmd, cases_for_validation

    def _upsert_samples_after_cases(
        self,
        cmd: command.UploadCasesCommand,
        cases_only_cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        uow: BaseUnitOfWork,
        success: bool,
        is_pending_before_cases_only_upsert: list[bool],
    ) -> bool:
        """Upload samples after cases and persist any resulting content IDs."""
        # Determine if there are samples to be created or updated
        if not cmd.case_batch.has_samples():
            return success

        # Upsert samples via seqdb service, again through full upload including verification
        curr_success = True
        if success:
            # Only upload samples if case upload succeeded
            sample_ids_by_case_index: dict[int, set[UUID]] = {}
            curr_success = self.upload_samples(
                cmd,
                batch_result,
                False,
                sample_ids_by_case_index=sample_ids_by_case_index,
            )
            if curr_success:
                # The upload of samples may have updated the case content with IDs of created read sets and seqs, so the cases in the database need to be updated with the new content.
                for case_for_upload, case_only_for_upload in zip(
                    cmd.case_batch.cases, cases_only_cmd.case_batch.cases
                ):
                    assert (
                        case_for_upload is not None and case_for_upload.case is not None
                    )
                    assert case_only_for_upload.case is not None
                    case_only_for_upload.case.content = case_for_upload.case.content
                for case_result, was_pending in zip(
                    batch_result.cases, is_pending_before_cases_only_upsert
                ):
                    # Reset case_result status to pending for cases that were pending before the cases only, since the content update may have fixed the issues that caused them to be failed, and they should be retried in the next batch upload attempt. Cases that were not pending before should keep their status since they may have other issues that need to be fixed.
                    if was_pending:
                        case_result.status = EtlStatus.PENDING
                        case_result.is_new = (
                            False  # TODO: Check if this fixes the actual bug
                        )
                success &= super().upsert_batch(cases_only_cmd, batch_result, uow)
                self._add_traces_to_skipped_cases(
                    cmd, batch_result, uow, sample_ids_by_case_index
                )
        success &= curr_success
        return success

    def _add_traces_to_skipped_cases(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        uow: BaseUnitOfWork,
        sample_ids_by_case_index: dict[int, set[UUID]],
    ) -> None:
        """Add the sample traces of existing cases that the upload skipped.

        With `on_exists=SKIP`, an existing case is not written, while its samples
        are still stored with the case in Sample.casedb_case_trace. Without this
        step, the sample would point to the case but the case not back to the
        sample. Only Case.seqdb_sample_trace gets the samples that trace to the
        case (see `_trace_cases_to_samples`), in the case unit of work; the rest of
        the skipped case stays untouched as `on_exists=SKIP` demands.

        Args:
            cmd: The case upload command.
            batch_result: The case batch result, after the case upserts.
            uow: The case unit of work.
            sample_ids_by_case_index: Per case index, the samples that trace to it.
        """
        traces: dict[UUID, dict[str, dict[UUID, UUID | None]]] = {}
        for case_index, sample_ids in sample_ids_by_case_index.items():
            case = cmd.case_batch.cases[case_index].case
            case_result = batch_result.cases[case_index]
            if (
                case is None
                or not sample_ids
                or case_result.status != EtlStatus.SKIPPED
                or case_result.is_new
                or self.is_null(case_result.id)
            ):
                continue
            assert case_result.id is not None
            traces[case_result.id] = {
                "seqdb_sample_trace": dict.fromkeys(sample_ids, None)
            }
        if not traces:
            return
        trace_result = add_traces_in_uow(
            self.service,
            uow,
            None if cmd.user is None else cmd.user.id,
            model.Case,
            traces,
        )
        if trace_result.missing_ids:
            batch_result.add_warning(
                "9d27c4e1",
                f"Skipped cases not found when adding their sample traces: "
                f"{sorted(str(x) for x in trace_result.missing_ids)}",
            )

    def _validate_merged_content(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        existing_content_by_id: dict[UUID, dict],
    ) -> None:
        """Re-validate content merged with each case's stored content.

        This catches inconsistencies in the resulting state, not just in the incoming
        change.

        The merge and validation temporarily replace each case's content
        with the full merged state (existing content with the incoming
        change applied, so deleted keys are simply absent rather than
        explicitly None) directly on the real case object, since
        CaseValidator.validate_and_transform mutates the case in place for
        more than just content (e.g. it recalculates timed_at). Afterward,
        only the deleted keys are put back as explicit None: the generic
        upsert that runs after this re-derives its own diff from a fresh DB
        read and can only detect a deletion via an explicit {key: None}
        entry, not a key's mere absence. Added or changed keys are already
        correctly represented by their new value in the merged content, so
        only deletions need reinstating; anything else validation may do to
        content in place (e.g. normalizing a value) is left untouched.
        """
        deleted_col_ids_by_case_id: dict[UUID, set[UUID]] = {}
        for case_for_upload in cmd.case_batch.cases:
            case = case_for_upload.case
            if case is None:
                continue
            existing_content = existing_content_by_id.get(case.id)  # type: ignore[arg-type]
            if existing_content is None:
                continue
            deleted_col_ids_by_case_id[case.id] = {  # type: ignore[index]
                col_id for col_id, value in case.content.items() if value is None
            }
            merged_content = dict(existing_content)
            BatchUploader.update_sub_field_dict(merged_content, case.content)
            case.content = merged_content

        complete_case_type = self._get_complete_case_type(cmd, ignore_abac=True)
        case_validator = self._get_case_validator(
            complete_case_type,
            cmd.user.id if cmd.user and cmd.user.id else NULL_ID,
        )
        case_validator.validate_and_transform(cmd, batch_result)

        for case_for_upload in cmd.case_batch.cases:
            case = case_for_upload.case
            if case is None:
                continue
            deleted_col_ids = deleted_col_ids_by_case_id.get(case.id)  # type: ignore[arg-type]
            if not deleted_col_ids:
                continue
            for col_id in deleted_col_ids:
                case.content[col_id] = None

    def upload_samples(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        verify_only: bool,
        sample_ids_by_case_index: dict[int, set[UUID]] | None = None,
    ) -> bool:
        """Verify or upload seqdb samples and map results back to cases.

        The method mutates sample result IDs, statuses, and logs in ``batch_result``.
        Successful child IDs are also written into case content in ``cmd``.

        Args:
            cmd: Case upload command containing read sets and sequences.
            batch_result: Case batch result receiving mapped seqdb outcomes.
            verify_only: Whether seqdb should verify without persisting samples.
            sample_ids_by_case_index: If given, receives per case index the
                samples added to its Case.seqdb_sample_trace.

        Returns:
            Whether sample preparation and seqdb handling completed without failures.
        """
        success = True
        # Get UploadSamplesCommand for any samples to be created
        curr_success, upload_samples_cmd, sample_case_index_map = (
            self._get_upload_samples_command(cmd, batch_result)
        )
        success &= curr_success
        if not success:
            # There were issues with the samples to be uploaded that should prevent the upload from being attempted, such as missing case for read sets or seqs.
            return success
        if upload_samples_cmd is None:
            # No samples to verify
            return success

        # Upload to seqdb, possibly only verifying
        upload_samples_cmd.verify_only = verify_only
        # Upsert samples via seqdb service, again through full upload including verification
        seqdb_retval: seqdb_model.SampleBatchUploadResult = self.service.app.handle(
            upload_samples_cmd
        )
        success = seqdb_retval.get_status_count()[EtlStatus.FAILED] == 0

        # Map verification results back to cases and child IDs back to cases
        for sample_index, sample_result in enumerate(seqdb_retval.samples):
            # Map read sets back to cases
            self._map_one_child_result_collection(
                cmd,
                batch_result,
                sample_case_index_map,
                sample_index,
                seqdb_model.ReadSetForUpload,
                "read_sets",
                sample_result.read_sets,
            )
            # Map seqs back to cases
            self._map_one_child_result_collection(
                cmd,
                batch_result,
                sample_case_index_map,
                sample_index,
                seqdb_model.SeqForUpload,
                "seqs",
                sample_result.seqs,
            )

        if not verify_only:
            missing_sample_ids = self._add_traces_to_skipped_samples(
                cmd, batch_result, upload_samples_cmd, seqdb_retval
            )
            self._trace_cases_to_samples(
                cmd,
                upload_samples_cmd,
                seqdb_retval,
                missing_sample_ids,
                sample_ids_by_case_index,
            )
        return success

    def _trace_cases_to_samples(
        self,
        cmd: command.UploadCasesCommand,
        upload_samples_cmd: seqdb_command.UploadSamplesCommand,
        seqdb_retval: seqdb_model.SampleBatchUploadResult,
        missing_sample_ids: set[UUID],
        sample_ids_by_case_index: dict[int, set[UUID]] | None,
    ) -> None:
        """Add each sample to Case.seqdb_sample_trace of the cases it traces to.

        A case gets a sample, as {sample_id: None}, exactly when the sample's
        Sample.casedb_case_trace entry for that case was stored, so both directions
        match. That is so when the sample was created or updated, or when it existed
        and was skipped: then the entry was already stored (identical content) or
        added by `_add_traces_to_skipped_samples` (`on_exists=SKIP`). Whether the
        read sets and seqs of the case were stored does not matter: with
        `on_new=SKIP`, a new child is left out while its existing sample is still
        updated with the trace.

        Args:
            cmd: The case upload command, whose cases get the traces.
            upload_samples_cmd: The sample upload command sent to SEQDB.
            seqdb_retval: The SEQDB result of that command.
            missing_sample_ids: Skipped samples whose trace could not be added.
            sample_ids_by_case_index: If given, receives per case index the
                samples added to its trace.
        """
        case_indices_by_id: dict[UUID, list[int]] = defaultdict(list)
        for case_index, case_for_upload in enumerate(cmd.case_batch.cases):
            case = case_for_upload.case
            if case is not None and not self.is_null(case.id):
                assert case.id is not None
                case_indices_by_id[case.id].append(case_index)
        for sample_for_upload, sample_result in zip(
            upload_samples_cmd.sample_batch.samples, seqdb_retval.samples
        ):
            sample = sample_for_upload.sample
            sample_id = sample_result.id
            if (
                sample is None
                or sample_id is None
                or self.is_null(sample_id)
                or sample_id in missing_sample_ids
                or not self._is_case_trace_of_sample_stored(sample_result)
            ):
                continue
            for case_id in sample.casedb_case_trace:
                for case_index in case_indices_by_id.get(case_id, []):
                    case = cmd.case_batch.cases[case_index].case
                    assert case is not None
                    case.seqdb_sample_trace.setdefault(sample_id, None)
                    if sample_ids_by_case_index is not None:
                        sample_ids_by_case_index.setdefault(case_index, set()).add(
                            sample_id
                        )

    @staticmethod
    def _is_case_trace_of_sample_stored(
        sample_result: seqdb_model.SampleUploadResult,
    ) -> bool:
        """Whether the sample upload stored the sample with its case trace."""
        if sample_result.status in (EtlStatus.CREATED, EtlStatus.UPDATED):
            return True
        return sample_result.status == EtlStatus.SKIPPED and not sample_result.is_new

    def _add_traces_to_skipped_samples(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        upload_samples_cmd: seqdb_command.UploadSamplesCommand,
        seqdb_retval: seqdb_model.SampleBatchUploadResult,
    ) -> set[UUID]:
        """Add the case traces of existing samples that the upload skipped.

        With `on_exists=SKIP`, an existing sample is not written, so the
        Sample.casedb_case_trace entries built for it are lost, while its new
        read sets and seqs are still stored and their cases get the sample in
        Case.seqdb_sample_trace. Without this step, the case would point to the
        sample but the sample not back to the case. The entries are added with
        `AddSampleTracesCommand`, which changes only the trace field, so the rest
        of the skipped sample stays untouched as `on_exists=SKIP` demands.

        Returns:
            The skipped samples that no longer exist, so got no traces.
        """
        traces: dict[UUID, dict[str, dict[UUID, UUID | None]]] = {}
        for sample_for_upload, sample_result in zip(
            upload_samples_cmd.sample_batch.samples, seqdb_retval.samples
        ):
            sample = sample_for_upload.sample
            if (
                sample is None
                or not sample.casedb_case_trace
                or sample_result.status != EtlStatus.SKIPPED
                or sample_result.is_new
                or self.is_null(sample_result.id)
            ):
                continue
            assert sample_result.id is not None
            traces[sample_result.id] = {
                "casedb_case_trace": dict(sample.casedb_case_trace)
            }
        if not traces:
            return set()
        trace_result: seqdb_model.TraceUpdateResult = self.service.app.handle(
            seqdb_command.AddSampleTracesCommand(user=cmd.user, traces=traces)
        )
        if trace_result.missing_ids:
            batch_result.add_warning(
                "3f9b6d20",
                f"Skipped samples not found when adding their case traces: "
                f"{sorted(str(x) for x in trace_result.missing_ids)}",
            )
        return set(trace_result.missing_ids)

    @staticmethod
    def _map_one_child_result_collection(
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        sample_case_index_map: dict[type[Any], dict[tuple[int, int], tuple[int, int]]],
        sample_index: int,
        child_model_class: type[Any],
        child_field_name: str,
        seqdb_results: list[Any] | None,
    ) -> None:
        """Map one seqdb result collection to its corresponding CASEDB children."""
        for result_index, seqdb_result in enumerate(seqdb_results or []):
            case_index, child_index = sample_case_index_map[child_model_class][
                (sample_index, result_index)
            ]
            case = cmd.case_batch.cases[case_index]
            assert case is not None and case.case is not None
            case_result = batch_result.cases[case_index]
            child_result = getattr(case_result, child_field_name)[child_index]  # type: ignore[index]
            child_result.id = seqdb_result.id
            child_result.status = seqdb_result.status
            child_result.add_logs(seqdb_result.logs)
            children = getattr(case, child_field_name)
            assert children is not None
            # only update content if there is an ID, otherwise a unknown value appears in the content,
            # causing a data validation issue in the case upload
            if seqdb_result.id is not None:
                case.case.content[children[child_index].col_id] = str(seqdb_result.id)

    def _set_default_created_in_data_collection_id(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> bool:
        """Apply the default creation collection to new cases in place.

        Sets ``created_in_data_collection_id`` on eligible case objects and records
        informational or error entries in ``batch_result``.

        This does not check that created_in_data_collection_id for an existing case
        would be altered: this is assumed to have been checked through immutability
        of fields. It also does not replace any
        created_in_data_collection_id=NULL_ID of an existing case with the actual
        created_in_data_collection_id.

        Args:
            cmd: Upload command containing cases and the optional default collection.
            batch_result: Result receiving defaulting information or errors.

        Returns:
            Whether the default was valid and every new case obtained a collection.
        """
        success = True

        # Verify default created_in_data_collection_id, if provided, is a valid data collection ID
        has_default_created_in_data_collection_id = not self.is_null(
            cmd.default_created_in_data_collection_id
        )
        if has_default_created_in_data_collection_id:
            is_existing = self.service.app.handle(
                command.DataCollectionCrudCommand(
                    user=cmd.user,
                    operation=CrudOperation.EXISTS_SOME,
                    obj_ids=[cmd.default_created_in_data_collection_id],
                )
            )
            if not is_existing:
                batch_result.add_error(
                    "d1f9e8c3",
                    f"Default created_in_data_collection_id {cmd.default_created_in_data_collection_id} does not exist.",
                )
                success = False

        # Set default created_in_data_collection_id where relevant
        for case_for_upload, case_result in zip(
            cmd.case_batch.cases, batch_result.cases
        ):
            if not case_result.is_new:
                # Existing case: nothing to do
                continue
            case = case_for_upload.case
            assert case is not None
            if not self.is_null(case.created_in_data_collection_id):
                # created_in_data_collection_id provided at case level: nothing to do
                continue
            if has_default_created_in_data_collection_id:
                # Set default created_in_data_collection_id at case level
                case.created_in_data_collection_id = (
                    cmd.default_created_in_data_collection_id
                )
                case_result.add_info(
                    "d2a7b9f4",
                    f"created_in_data_collection_id set to default value {cmd.default_created_in_data_collection_id}.",
                )
            else:
                case_result.add_error(
                    "c1f8e9d4",
                    "created_in_data_collection_id not provided and no default available.",
                )
                success = False
        return success

    def _verify_abac_rights(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        uow: BaseUnitOfWork,
    ) -> bool:
        """Filter uploaded values according to per-case ABAC rights.

        This requires knowing per case
        whether it already exists in the database and what data collection(s) it
        belongs to, since ABAC rights are based on data collection membership. This
        information is only determined during batch verification, so ABAC rights are
        verified here rather than in verify_user_rights.

        This method assumes that the cases have already been verified to be valid in
        terms of existence of parents and children, and filling in
        case.created_in_data_collection_id.

        Columns without write access are removed from command content in place and
        recorded as unauthorized data issues. The method deliberately reports an
        inaccessible column as unknown when the user also lacks read access.

        Args:
            cmd: Upload command whose case content is filtered in place.
            batch_result: Result receiving authorization data issues.
            uow: Active unit of work used to load existing case associations.

        Returns:
            Whether case-creation rights were valid for every new case.
        """
        success = True
        # Get complete CaseType with no ABAC applied to get all columns for validation
        complete_case_type = self._get_complete_case_type(cmd, ignore_abac=True)
        # Get private data collections in which the user may create new cases
        allowed_created_data_collection_ids = {
            data_collection_id
            for data_collection_id, access_abac in complete_case_type.case_type_access_abacs.items()
            if access_abac.is_private and access_abac.add_case
        }
        # Get data collection IDs for each case
        case_data_collections = self._get_case_data_collections(cmd, batch_result, uow)
        # Get readable and writeable columns for each unique combination of data collection IDs
        column_access_by_collections: dict[
            frozenset[UUID], tuple[set[UUID], set[UUID]]
        ] = {}
        for case_for_upload, case_result, data_collection_ids in zip(
            cmd.case_batch.cases, batch_result.cases, case_data_collections
        ):
            content: dict[UUID, str | None] | None = (
                case_for_upload.case.content
                if case_for_upload.case is not None
                else None
            )
            col_ids = (
                # Get all column IDs that would be written, including those from the case content, read sets and seqs
                (set(content) if content is not None else set())
                | {x.col_id for x in case_for_upload.read_sets or []}
                | {x.col_id for x in case_for_upload.seqs or []}
            )
            success &= self._verify_case_creation_access(
                case_for_upload,
                case_result,
                allowed_created_data_collection_ids,
            )
            readable_col_ids, writeable_col_ids = (
                self._get_column_access_for_collections(
                    complete_case_type,
                    data_collection_ids,
                    column_access_by_collections,
                )
            )
            self._record_unwritable_column_issues(
                content,
                col_ids,
                readable_col_ids,
                writeable_col_ids,
                case_result,
            )

        return success

    @staticmethod
    def _verify_case_creation_access(
        case_for_upload: model.CaseForUpload,
        case_result: Any,
        allowed_created_data_collection_ids: set[UUID],
    ) -> bool:
        """Check whether a new case may be created in its target collection."""
        # Determine if the case, if new, may be created by this user
        if not case_result.is_new:
            return True
        case = case_for_upload.case
        assert case is not None
        if case.created_in_data_collection_id in allowed_created_data_collection_ids:
            return True
        # Case would be created in a data collection in which the user has no create access
        case_result.add_error(
            "29e256f1",
            f"Not allowed to create cases in data collection {case.created_in_data_collection_id}",
        )
        return False

    @staticmethod
    def _get_column_access_for_collections(
        complete_case_type: model.CompleteCaseType,
        data_collection_ids: frozenset[UUID],
        cache: dict[frozenset[UUID], tuple[set[UUID], set[UUID]]],
    ) -> tuple[set[UUID], set[UUID]]:
        """Return cached readable and writable columns for collection membership."""
        # Retrieve readable_col_ids, writeable_col_ids for this combination of data_collection_ids, or calculate and cache if not seen before
        cached_access = cache.get(data_collection_ids)
        if cached_access is not None:
            return cached_access
        readable_col_ids: set[UUID] = set()
        writeable_col_ids: set[UUID] = set()
        for data_collection_id in data_collection_ids:
            access_abac = complete_case_type.case_type_access_abacs.get(
                data_collection_id
            )
            if access_abac is None:
                # Case data collection not found in CaseType access ABACs for this user -> no access to any columns for this data collection
                continue
            readable_col_ids.update(access_abac.read_col_ids)
            writeable_col_ids.update(access_abac.write_col_ids)
        access = readable_col_ids, writeable_col_ids
        cache[data_collection_ids] = access
        return access

    @staticmethod
    def _record_unwritable_column_issues(
        content: dict[UUID, str | None] | None,
        col_ids: set[UUID],
        readable_col_ids: set[UUID],
        writeable_col_ids: set[UUID],
        case_result: Any,
    ) -> None:
        """Remove unwritable content and append an unauthorized issue per column."""
        # Check if all provided columns are writeable
        # All columns are writeable -> no ABAC issues
        # Go over columns with no write access -> remove value and add data issue
        for col_id in col_ids - writeable_col_ids:
            # Column is not in content, so it must be from a read set or seq. These are not included in the content and therefore no value can be removed, but a data issue should still be added if there is no write access.
            orig_value = (
                content.pop(col_id)
                if content is not None and col_id in content
                else None
            )
            if col_id in readable_col_ids:
                # Read access but no write access -> not authorized but informative message since the user can see the column but not update it
                code = "3e7c1a9f"
                message = "No write access, only read access"
            else:
                # No access to this col_id, whether it actually exists or not -> treat as unauthorized since the user should not know the difference
                code = "a7b3f9d2"
                message = "Unknown Col"
            case_result.data_issues.append(
                model.CaseDataIssue(
                    col_id=col_id,
                    original_value=orig_value,
                    updated_value=None,
                    data_issue_type=DataIssueType.UNAUTHORIZED,
                    code=code,
                    message=message,
                )
            )

    def _verify_case_content(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> bool:
        """Validate case content and update result statuses in place.

        Args:
            cmd: Upload command whose case values and dates may be normalized.
            batch_result: Result receiving validated content, issues, and statuses.

        Returns:
            Whether validation introduced no additional failed case results.
        """
        success = True
        # Initialize some
        status_count_before = batch_result.get_status_count()
        complete_case_type = self._get_complete_case_type(cmd)
        case_validator = self._get_case_validator(
            complete_case_type, cmd.user.id if cmd.user and cmd.user.id else NULL_ID
        )

        # Validate and transform each case
        case_validator.validate_and_transform(cmd, batch_result)

        # Update status of each result with data issues found
        for case_result in batch_result.cases:
            case_result.update_status_with_data_issues()

        # Update batch status if necessary
        status_count_after = batch_result.get_status_count()
        if status_count_after[EtlStatus.FAILED] > status_count_before[EtlStatus.FAILED]:
            success = False
        return success

    def _get_complete_case_type(
        self, cmd: command.UploadCasesCommand, ignore_abac: bool = False
    ) -> model.CompleteCaseType:
        """Retrieve complete case-type metadata with optional ABAC bypass.

        Args:
            cmd: Upload command providing the case type, user, and policy instances.
            ignore_abac: Whether to dispatch metadata retrieval without a user.

        Returns:
            Complete metadata for the command's case type.
        """
        case_type_id = cmd.case_type_id
        user: model.User | None
        if ignore_abac:
            # Get complete CaseType without ABAC restrictions
            user = None
        else:
            user = cmd.user
        sub_cmd = command.RetrieveCompleteCaseTypeCommand(
            user=user, case_type_id=case_type_id
        )
        if not ignore_abac:
            sub_cmd._policies.extend(cmd._policies)
        complete_case_type: model.CompleteCaseType = (
            self.service.retrieve_complete_case_type(sub_cmd)
        )
        return complete_case_type

    def _get_case_data_collections(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
        uow: BaseUnitOfWork,
    ) -> list[frozenset[UUID]]:
        """Get all data collections associated with each uploaded case.

        Includes both the creation collection and persisted collection links for
        existing cases. Results retain upload-case order.

        Args:
            cmd: Upload command containing the cases.
            batch_result: Result indicating which cases already exist.
            uow: Active unit of work used to retrieve persisted links.

        Returns:
            A collection-ID set for each uploaded case in matching order.
        """
        # Get case IDs, their created in data collection IDs and whether the case is existing
        case_id_created_in_data_collection_ids = []
        for x, y in zip(cmd.case_batch.cases, batch_result.cases):
            case_id = cast(UUID, x.id)
            created_in_data_collection_id = (
                x.case.created_in_data_collection_id if x.case is not None else NULL_ID
            )
            is_existing = not y.is_new
            case_id_created_in_data_collection_ids.append(
                (
                    case_id,
                    created_in_data_collection_id,
                    is_existing,
                    {created_in_data_collection_id},
                )
            )

        # Get CaseDataCollectionLink objects for existing cases
        case_data_collection_links: list[model.CaseDataCollectionLink] = []
        if any(
            x[2] for x in case_id_created_in_data_collection_ids
        ):  # Only query for links if there are any existing cases, since links can only exist for existing cases:
            case_data_collection_links = self.service.repository.crud(
                uow,
                None if cmd.user is None else cmd.user.id,
                model.CaseDataCollectionLink,
                CrudOperation.READ_ALL,
                filter=UuidSetFilter(
                    key="case_id",
                    members=frozenset(
                        [x[0] for x in case_id_created_in_data_collection_ids if x[2]]
                    ),
                ),
            )
            # Add data collection IDs from links to the sets in case_id_created_in_data_collection_ids. Optimised by sorting both lists by case ID and iterating through them in a single pass, relying on the fact that the links for each case are grouped together since they have the same case ID.
            case_id_to_idx = {
                x[0]: i for i, x in enumerate(case_id_created_in_data_collection_ids)
            }
            case_data_collection_links.sort(key=lambda x: x.case_id)
            curr_case_id: UUID = NULL_ID
            curr_set: set[UUID] = set()
            case_idx = -1
            for link in case_data_collection_links:
                if link.case_id != curr_case_id:
                    curr_case_id = link.case_id
                    case_idx = case_id_to_idx[curr_case_id]
                    curr_set = case_id_created_in_data_collection_ids[case_idx][3]
                curr_set.add(link.data_collection_id)

        # Create output as list of frozenset
        case_data_collections = [
            frozenset(x[3]) for x in case_id_created_in_data_collection_ids
        ]

        return case_data_collections

    def _get_case_validator(
        self, complete_case_type: model.CompleteCaseType, user_id: UUID
    ) -> CaseValidator:
        """Create a validator for complete case-type metadata.

        Args:
            complete_case_type: Metadata against which content is validated.
            user_id: Identifier associated with the validation context.

        Returns:
            Initialized case validator.
        """
        return CaseValidator(self.service, complete_case_type, user_id)

    def _get_upload_samples_command(
        self,
        cmd: UploadBatchCommandMixin,
        batch_result: BaseBatchUploadResult,
    ) -> tuple[
        bool,
        seqdb_command.UploadSamplesCommand | None,
        dict[type[model.Model], dict[tuple[int, int], tuple[int, int]]],
    ]:
        """Build a seqdb upload command and child-to-case index mappings.

        The batch ID is set to
        the first 16 bytes of sha256 hash of the ID of the UploadCasesCommand, so that
        the link can be made between the two batches.

        Missing parent cases mark affected child results failed in place.

        Args:
            cmd: Upload command from which samples are extracted.
            batch_result: Result receiving missing-parent failures.

        Returns:
            Success, an optional seqdb upload command, and child index mappings.

        Raises:
            InvalidArgumentsError: If the command or result has the wrong type.
        """
        # Initialise some
        success = True
        if not isinstance(cmd, command.UploadCasesCommand):
            raise exc.InvalidArgumentsError("7b5a31ae", _INVALID_COMMAND_TYPE)
        if not isinstance(batch_result, model.CaseBatchUploadResult):
            raise exc.InvalidArgumentsError("e46018b7", _INVALID_RETURN_VALUE_TYPE)

        success, samples_for_upload, child_index_map = self._build_sample_upload_batch(
            cmd, batch_result
        )
        # Create command if any samples for upload were found
        if not samples_for_upload:
            return success, None, child_index_map
        batch_id = UUID(sha256(cmd.id.bytes).digest()[:16].hex())
        upload_samples_cmd = seqdb_command.UploadSamplesCommand(
            user=cmd.user,
            sample_batch=seqdb_model.SampleBatchForUpload(
                id=batch_id, samples=samples_for_upload
            ),
            on_exists=cmd.on_exists,  # type: ignore[call-arg]
            on_new=cmd.on_new,  # type: ignore[call-arg]
        )
        return success, upload_samples_cmd, child_index_map

    def _build_sample_upload_batch(
        self,
        cmd: command.UploadCasesCommand,
        batch_result: model.CaseBatchUploadResult,
    ) -> tuple[
        bool,
        list[seqdb_model.SampleForUpload],
        dict[type[model.Model], dict[tuple[int, int], tuple[int, int]]],
    ]:
        """Collect deduplicated samples and their CASEDB child index mappings."""
        success = True
        samples_for_upload: list[seqdb_model.SampleForUpload] = []
        sample_id_to_index_map: dict[UUID, int] = {}
        sample_external_id_to_index_map: dict[IdentifierForUpload, int] = {}
        sample_case_index_map: dict[int, int] = {}
        child_index_map: dict[
            type[model.Model], dict[tuple[int, int], tuple[int, int]]
        ] = defaultdict(dict)
        identity_errors: list[str] = []
        # Process cases to extract samples for upload
        for case_index, (case_for_upload, case_result) in enumerate(
            zip(cmd.case_batch.cases, batch_result.cases)
        ):
            success &= self._append_read_sets_for_sample_upload(
                cmd,
                case_index,
                case_for_upload,
                case_result,
                samples_for_upload,
                sample_id_to_index_map,
                sample_external_id_to_index_map,
                sample_case_index_map,
                child_index_map,
                identity_errors,
            )
            if identity_errors:
                batch_result.add_error(
                    _INCONSISTENT_SAMPLE_ID_MAPPING_CODE, identity_errors[0]
                )
                return False, [], {}
            success &= self._append_seqs_for_sample_upload(
                cmd,
                case_index,
                case_for_upload,
                case_result,
                samples_for_upload,
                sample_id_to_index_map,
                sample_external_id_to_index_map,
                sample_case_index_map,
                child_index_map,
                identity_errors,
            )
            if identity_errors:
                batch_result.add_error(
                    _INCONSISTENT_SAMPLE_ID_MAPPING_CODE, identity_errors[0]
                )
                return False, [], {}
        return success, samples_for_upload, child_index_map

    def _get_or_create_sample_for_upload(
        self,
        cmd: command.UploadCasesCommand,
        case_index: int,
        sample_id: UUID | None,
        external_sample_id: IdentifierForUpload | None,
        samples_for_upload: list[seqdb_model.SampleForUpload],
        sample_id_to_index_map: dict[UUID, int],
        sample_external_id_to_index_map: dict[IdentifierForUpload, int],
        sample_case_index_map: dict[int, int],
        identity_errors: list[str],
    ) -> int | None:
        """Find or create a sample, reporting identity conflicts through the output list."""
        has_id = not self.is_null(sample_id)
        has_external_id = external_sample_id is not None
        sample_index_by_id = sample_id_to_index_map.get(sample_id) if has_id else None
        sample_index_by_external_id = (
            sample_external_id_to_index_map.get(external_sample_id)
            if has_external_id
            else None
        )
        if (
            sample_index_by_id is not None
            and sample_index_by_external_id is not None
            and sample_index_by_id != sample_index_by_external_id
        ):
            identity_errors.append(
                f"Inconsistent mapping of external sample identifier {external_sample_id} "
                f"to sample ID {sample_id}."
            )
            return None
        if sample_index_by_id is not None:
            if has_external_id and sample_index_by_external_id is None:
                assert external_sample_id is not None
                existing_sample = samples_for_upload[sample_index_by_id]
                if existing_sample.identifiers is None:
                    existing_sample.identifiers = []
                existing_sample.identifiers.append(external_sample_id)
                sample_external_id_to_index_map[external_sample_id] = sample_index_by_id
            return sample_index_by_id
        if sample_index_by_external_id is not None:
            assert external_sample_id is not None
            existing_sample = samples_for_upload[sample_index_by_external_id]
            if (
                has_id
                and not self.is_null(existing_sample.id)
                and existing_sample.id != sample_id
            ):
                identity_errors.append(
                    f"Inconsistent mapping of external sample identifier {external_sample_id} "
                    f"to sample ID {sample_id}; it was already mapped to {existing_sample.id}."
                )
                return None
            if has_id and self.is_null(existing_sample.id):
                assert sample_id is not None
                # An identifier-only sample can be upgraded when a later child supplies its UUID.
                existing_sample.id = sample_id
                assert existing_sample.sample is not None
                existing_sample.sample.id = sample_id
                sample_id_to_index_map[sample_id] = sample_index_by_external_id
            return sample_index_by_external_id
        # Create a sample only after neither supplied identity resolves to an existing one.
        sample_for_upload_id = sample_id if has_id else NULL_ID
        sample_for_upload = seqdb_model.SampleForUpload(
            id=sample_for_upload_id,
            sample=seqdb_model.Sample(
                id=sample_for_upload_id,
                created_in_data_collection_id=cmd.default_created_in_data_collection_id,
            ),
            identifiers=[external_sample_id] if has_external_id else [],  # type: ignore[call-arg]
            read_sets=[],
            seqs=[],
        )
        sample_index = len(samples_for_upload)
        # Register both identities to keep later read-set and sequence children grouped.
        samples_for_upload.append(sample_for_upload)
        if has_id:
            assert sample_id is not None
            sample_id_to_index_map[sample_id] = sample_index
        if has_external_id:
            assert external_sample_id is not None
            sample_external_id_to_index_map[external_sample_id] = sample_index
        sample_case_index_map[sample_index] = case_index
        return sample_index

    def _trace_sample_to_case(
        self,
        sample_for_upload: seqdb_model.SampleForUpload,
        case: model.Case | None,
        case_result: model.CaseUploadResult,
    ) -> None:
        """Add the case to Sample.casedb_case_trace, as {case_id: case_type_id}.

        A sample shared by several cases of the batch gets each of them. A case
        without an ID yet (a new case during verification) is not traced; the
        upload that follows the case upsert traces it. A case that is not stored
        is not traced either: a failed case, or a new case left out by
        `on_new=SKIP`, which can come with its own ID. The trace is add-only, so
        an entry for a case that does not exist could never be removed.
        """
        sample = sample_for_upload.sample
        if case is None or sample is None or self.is_null(case.id):
            return
        if case_result.status == EtlStatus.FAILED or (
            case_result.is_new and case_result.status == EtlStatus.SKIPPED
        ):
            return
        assert case.id is not None
        sample.casedb_case_trace[case.id] = case.case_type_id

    def _append_read_sets_for_sample_upload(
        self,
        cmd: command.UploadCasesCommand,
        case_index: int,
        case_for_upload: model.CaseForUpload,
        case_result: Any,
        samples_for_upload: list[seqdb_model.SampleForUpload],
        sample_id_to_index_map: dict[UUID, int],
        sample_external_id_to_index_map: dict[IdentifierForUpload, int],
        sample_case_index_map: dict[int, int],
        child_index_map: dict[
            type[model.Model], dict[tuple[int, int], tuple[int, int]]
        ],
        identity_errors: list[str],
    ) -> bool:
        """Append read sets and record their source-case indices."""
        success = True
        # Add read sets
        for child_index, read_set in enumerate(case_for_upload.read_sets or []):
            sample_index = self._get_or_create_sample_for_upload(
                cmd,
                case_index,
                read_set.sample_id,
                read_set.other_sample_identifier,
                samples_for_upload,
                sample_id_to_index_map,
                sample_external_id_to_index_map,
                sample_case_index_map,
                identity_errors,
            )
            if sample_index is None:
                return False
            sample_for_upload = samples_for_upload[sample_index]
            self._trace_sample_to_case(
                sample_for_upload, case_for_upload.case, case_result
            )
            assert sample_for_upload.read_sets is not None
            # Add read set
            sample_for_upload.read_sets.append(
                seqdb_model.ReadSetForUpload(
                    sample_id=NULL_ID,
                    protocol_id=read_set.protocol_id,
                )
            )
            child_index_map[seqdb_model.ReadSetForUpload][
                (sample_index, child_index)
            ] = (case_index, child_index)
            if case_for_upload.case is None:
                success = False
                # Case is required for read sets, so if there is no case, the read set cannot be uploaded and should be marked as failed with an appropriate message
                curr_result = case_result.read_sets[child_index]  # type: ignore[index]
                curr_result.status = EtlStatus.FAILED
                curr_result.add_error(
                    "cea1cae9",
                    "Case must be provided for read sets to be uploaded",
                )
        return success

    def _append_seqs_for_sample_upload(
        self,
        cmd: command.UploadCasesCommand,
        case_index: int,
        case_for_upload: model.CaseForUpload,
        case_result: Any,
        samples_for_upload: list[seqdb_model.SampleForUpload],
        sample_id_to_index_map: dict[UUID, int],
        sample_external_id_to_index_map: dict[IdentifierForUpload, int],
        sample_case_index_map: dict[int, int],
        child_index_map: dict[
            type[model.Model], dict[tuple[int, int], tuple[int, int]]
        ],
        identity_errors: list[str],
    ) -> bool:
        """Append sequences and record their source-case indices."""
        success = True
        # Add seqs
        for child_index, seq in enumerate(case_for_upload.seqs or []):
            sample_index = self._get_or_create_sample_for_upload(
                cmd,
                case_index,
                seq.sample_id,
                seq.other_sample_identifier,
                samples_for_upload,
                sample_id_to_index_map,
                sample_external_id_to_index_map,
                sample_case_index_map,
                identity_errors,
            )
            if sample_index is None:
                return False
            sample_for_upload = samples_for_upload[sample_index]
            self._trace_sample_to_case(
                sample_for_upload, case_for_upload.case, case_result
            )
            assert sample_for_upload.seqs is not None
            # Add sequence
            sample_for_upload.seqs.append(
                seqdb_model.SeqForUpload(
                    sample_id=NULL_ID,
                    protocol_id=seq.protocol_id,
                )
            )
            child_index_map[seqdb_model.SeqForUpload][(sample_index, child_index)] = (
                case_index,
                child_index,
            )
            if case_for_upload.case is None:
                success = False
                assert case_result.seqs is not None
                # Case is required for seqs, so if there is no case, the seq cannot be uploaded and should be marked as failed with an appropriate message
                curr_result = case_result.seqs[child_index]  # type: ignore[index]
                curr_result.status = EtlStatus.FAILED
                curr_result.add_error(
                    "1f1c3c29",
                    "Case must be provided for seqs to be uploaded",
                )
        return success


def case_service_upload_cases(
    self: BaseCaseService, cmd: command.UploadCasesCommand
) -> model.CaseBatchUploadResult:
    """Upload a case batch unless case upload is disabled.

    Args:
        self: Case service handling the upload.
        cmd: Case batch upload command.

    Returns:
        Batch result populated by verification and persistence.

    Raises:
        FeatureDisabledServiceError: If the case upload feature is disabled.
    """
    if self.app.get_feature_flag(enum.FeatureFlag.DISABLE_UPLOAD):
        raise exc.FeatureDisabledServiceError("a756246d", "Upload is disabled")
    batch_uploader = CaseBatchUploader(cast(BaseService, self))

    batch_result: model.CaseBatchUploadResult = batch_uploader.upload_batch(cmd)  # type: ignore[assignment]
    return batch_result
