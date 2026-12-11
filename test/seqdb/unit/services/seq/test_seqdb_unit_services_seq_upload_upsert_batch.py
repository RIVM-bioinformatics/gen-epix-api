"""Tests for sequence batch upsert behavior."""

from typing import Any
from uuid import uuid4

import pytest

from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import model
from gen_epix.seqdb.services.seq.upload_upsert_batch import (
    _create_batch_protocols,
    _create_sample_refdata,
)
from test.seqdb.unit.services.seq.test_seqdb_unit_services_seq_upload_verify_batch import (
    BaseUploadTestCase,
)


@pytest.mark.scenario_ids("TC-11-13-01")
class TestConcurrentModificationError(BaseUploadTestCase):
    """Test that ConcurrentModificationError in distance calculation is a soft failure."""

    def test_concurrent_modification_does_not_raise(self) -> None:
        """ConcurrentModificationError in distance calc becomes a batch warning."""
        from gen_epix.fastapp.exc import ConcurrentModificationError

        profile = self.create_seq_profile_for_upload(sample_id=self.sample_id)
        sample = self.create_sample_for_upload(
            sample_id=self.sample_id, seq_profiles=[profile]
        )
        cmd, batch_result = self.create_command_and_result_for_samples(sample)

        # Simulate a freshly written profile result so _update_profile_distances
        # collects it.
        profile_result = self.get_only_allele_profile_result(batch_result)
        profile_result.status = EtlStatus.CREATED
        profile_result.id = uuid4()

        # app.handle raises ConcurrentModificationError for the distance command.
        self.service.app.handle.side_effect = ConcurrentModificationError(
            "test_code", "concurrent modification during test"
        )

        from gen_epix.seqdb.services.seq.upload_upsert_batch import (
            _update_profile_distances,
        )

        success = _update_profile_distances(
            self.batch_uploader, cmd, batch_result, self.uow
        )

        # No exception should escape; batch_result.seq_distances stays None.
        assert success
        assert batch_result.seq_distances is None
        assert batch_result.has_log_code("b3e1f49a")
        # Sample result must not be FAILED.
        assert profile_result.status != EtlStatus.FAILED

    def test_calculate_distances_false_skips_distance_calculation(self) -> None:
        """When calculate_distances=False, _update_profile_distances returns early

        without calling app.handle, so no SeqDistance records are created."""
        from gen_epix.seqdb.services.seq.upload_upsert_batch import (
            _update_profile_distances,
        )

        profile = self.create_seq_profile_for_upload(sample_id=self.sample_id)
        sample = self.create_sample_for_upload(
            sample_id=self.sample_id, seq_profiles=[profile]
        )
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        cmd = cmd.model_copy(update={"calculate_distances": False})

        # Simulate a freshly written profile so it would normally be collected.
        profile_result = self.get_only_allele_profile_result(batch_result)
        profile_result.status = EtlStatus.CREATED
        profile_result.id = uuid4()

        success = _update_profile_distances(
            self.batch_uploader, cmd, batch_result, self.uow
        )

        assert success
        assert batch_result.seq_distances is None
        self.service.app.handle.assert_not_called()


def _protocol_for_upload(git_commit_hash: str) -> model.ProtocolForUpload:
    return model.ProtocolForUpload(
        code=f"custom-assembly-{git_commit_hash}",
        protocol_type=model.enum.ProtocolType.ASSEMBLY,
        git_repository_uri="https://github.com/example/juno-assembly",
        git_commit_hash=git_commit_hash,
    )


@pytest.mark.scenario_ids("TC-11-13-01")
class TestCreateBatchProtocols(BaseUploadTestCase):
    """The upsert creates the batch protocols that verification made pending."""

    def _crud_calls(self) -> list[tuple[CrudOperation, Any]]:
        return [
            (x.args[3], x.kwargs) for x in self.service.repository.crud.call_args_list
        ]

    def test_no_pending_protocols_creates_nothing(self) -> None:
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)

        _create_batch_protocols(self.batch_uploader, cmd, batch_result, self.uow)

        self.service.repository.crud.assert_not_called()
        assert not batch_result.has_log_code("a04e0236")

    def test_pending_protocols_are_created_as_protocols(self) -> None:
        protocol = _protocol_for_upload("a" * 40)
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        self.batch_uploader.pending_link_objs = {model.Protocol: [protocol]}
        self.service.repository.crud.side_effect = [[], [protocol.id]]

        _create_batch_protocols(self.batch_uploader, cmd, batch_result, self.uow)

        operations = [x[0] for x in self._crud_calls()]
        assert operations == [CrudOperation.READ_ALL, CrudOperation.CREATE_SOME]
        created = self._crud_calls()[1][1]["objs"]
        assert [type(x) for x in created] == [model.Protocol]
        assert created[0].model_dump() == protocol.to_protocol().model_dump()
        self.assertHasLogCode(batch_result, "a04e0236")
        assert "1 protocol(s) created" in str(batch_result.model_dump())

    def test_protocols_created_meanwhile_are_skipped(self) -> None:
        stored = _protocol_for_upload("a" * 40)
        new = _protocol_for_upload("b" * 40)
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        self.batch_uploader.pending_link_objs = {model.Protocol: [stored, new]}
        self.service.repository.crud.side_effect = [
            [model.Protocol.model_validate(stored.model_dump())],
            [new.id],
        ]

        assert _create_batch_protocols(self.batch_uploader, cmd, batch_result, self.uow)

        created = self._crud_calls()[1][1]["objs"]
        assert [x.id for x in created] == [new.id]

    def test_different_protocol_created_meanwhile_fails_the_batch(self) -> None:
        pending = _protocol_for_upload("a" * 40)
        stored = model.Protocol.model_validate(
            pending.model_dump() | {"code": f"different-{pending.code}"}
        )
        new = _protocol_for_upload("b" * 40)
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        self.batch_uploader.pending_link_objs = {model.Protocol: [pending, new]}
        self.service.repository.crud.side_effect = [[stored]]

        assert not _create_batch_protocols(
            self.batch_uploader, cmd, batch_result, self.uow
        )

        operations = [x[0] for x in self._crud_calls()]
        assert operations == [CrudOperation.READ_ALL]
        self.assertHasLogCode(batch_result, "963202a5")
        assert not batch_result.has_log_code("a04e0236")

    def test_all_created_meanwhile_creates_nothing(self) -> None:
        stored = _protocol_for_upload("a" * 40)
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        self.batch_uploader.pending_link_objs = {model.Protocol: [stored]}
        self.service.repository.crud.side_effect = [
            [model.Protocol.model_validate(stored.model_dump())]
        ]

        _create_batch_protocols(self.batch_uploader, cmd, batch_result, self.uow)

        operations = [x[0] for x in self._crud_calls()]
        assert operations == [CrudOperation.READ_ALL]
        assert "0 protocol(s) created" in str(batch_result.model_dump())

    def test_created_meanwhile_from_renamed_repository_is_skipped(self) -> None:
        """The repository URI only describes a protocol."""
        pending = _protocol_for_upload("a" * 40)
        stored = pending.to_protocol().model_copy(
            update={"git_repository_uri": "https://github.com/example/renamed"}
        )
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        self.batch_uploader.pending_link_objs = {model.Protocol: [pending]}
        self.service.repository.crud.side_effect = [[stored]]

        assert _create_batch_protocols(self.batch_uploader, cmd, batch_result, self.uow)

        assert not batch_result.has_log_code("963202a5")

    def test_protocols_are_created_before_alleles(self) -> None:
        protocol = _protocol_for_upload("a" * 40)
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="ACGT")
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(
            sample, alleles=[allele]
        )
        self.batch_uploader.pending_link_objs = {model.Protocol: [protocol]}
        self.service.repository.crud.side_effect = [[], [protocol.id], [allele.id]]

        assert _create_sample_refdata(self.batch_uploader, cmd, batch_result, self.uow)

        model_classes = [x.args[2] for x in self.service.repository.crud.call_args_list]
        assert model_classes == [model.Protocol, model.Protocol, model.Allele]

    def test_protocol_conflict_creates_no_alleles(self) -> None:
        pending = _protocol_for_upload("a" * 40)
        stored = model.Protocol.model_validate(
            pending.model_dump() | {"code": f"different-{pending.code}"}
        )
        allele = model.AlleleForUpload(locus_id=uuid4(), seq="ACGT")
        sample = self.create_sample_for_upload(sample_id=self.sample_id)
        cmd, batch_result = self.create_command_and_result_for_samples(
            sample, alleles=[allele]
        )
        self.batch_uploader.pending_link_objs = {model.Protocol: [pending]}
        self.service.repository.crud.side_effect = [[stored]]

        assert not _create_sample_refdata(
            self.batch_uploader, cmd, batch_result, self.uow
        )

        model_classes = [x.args[2] for x in self.service.repository.crud.call_args_list]
        assert model_classes == [model.Protocol]
