"""Unit tests for gen_epix.seqdb.services.seq.upload_verify_batch_protocols.

The repository is an in-memory store of protocols that applies the real query filters,
so the tests exercise the matching and anchor queries as well as the decisions.
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from gen_epix.seqdb.services.seq.upload_verify_batch_protocols import (
    _read_protocols,
    _verify_batch_protocols,
)
from test.seqdb.unit.services.seq.test_seqdb_unit_services_seq_upload_verify_batch import (
    BaseUploadTestCase,
)

_REPO_URI = "https://github.com/example/juno-assembly"
_OTHER_REPO_URI = "https://github.com/example/other-pipeline"
_PREFIX = "JUNO_ASSEMBLY"
_ANCHOR_HASH = "a" * 40
_NEW_HASH = "b" * 40


class FakeProtocolRepository:
    """In-memory protocol store standing in for repository.crud."""

    def __init__(self, stored: list[model.Protocol]) -> None:
        self.stored = list(stored)
        self.calls: list[tuple[CrudOperation, Any]] = []

    def crud(
        self,
        uow: Any,
        user_id: UUID | None,
        model_class: type[model.Model],
        operation: CrudOperation,
        obj_ids: list[UUID] | None = None,
        filter: Any = None,
        objs: list[model.Protocol] | None = None,
        **kwargs: Any,
    ) -> list[model.Protocol]:
        assert model_class is model.Protocol
        self.calls.append((operation, obj_ids if obj_ids is not None else filter))
        if operation == CrudOperation.READ_ALL:
            return [
                x
                for x in self.stored
                if filter is None or filter.match_row(x, is_model=True)
            ]
        if operation == CrudOperation.READ_SOME:
            assert obj_ids is not None
            stored_map = {x.id: x for x in self.stored}
            missing = set(obj_ids) - stored_map.keys()
            if missing:
                raise KeyError(f"Missing protocol ids {missing}")
            return [stored_map[x] for x in obj_ids]
        raise NotImplementedError(operation)


def _protocol_fields(
    code_prefix: str = _PREFIX,
    git_commit_hash: str = _NEW_HASH,
    **overrides: Any,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "code": f"{code_prefix}.{git_commit_hash}",
        "name": f"{code_prefix}.{git_commit_hash}",
        "protocol_type": enum.ProtocolType.ASSEMBLY,
        "git_repository_uri": _REPO_URI,
        "git_commit_hash": git_commit_hash,
    }
    fields.update(overrides)
    return fields


def _batch_protocol(**kwargs: Any) -> model.ProtocolForUpload:
    return model.ProtocolForUpload(**_protocol_fields(**kwargs))


def _stored_protocol(**kwargs: Any) -> model.Protocol:
    fields = _protocol_fields(**kwargs)
    fields.setdefault("id", model.Protocol.derive_id(fields["code"]))
    return model.Protocol(**fields)


def _anchor(**kwargs: Any) -> model.Protocol:
    return _stored_protocol(git_commit_hash=_ANCHOR_HASH, **kwargs)


class BaseBatchProtocolTestCase(BaseUploadTestCase):
    """Upload test case with an in-memory protocol store."""

    def set_stored(self, *protocols: model.Protocol) -> FakeProtocolRepository:
        repository = FakeProtocolRepository(list(protocols))
        self.service.repository.crud.side_effect = repository.crud
        return repository

    def create_command(
        self,
        protocols: list[model.ProtocolForUpload],
        seq_protocol_ids: list[UUID] | None = None,
        seq_protocol_codes: list[str] | None = None,
    ) -> tuple[command.UploadSamplesCommand, model.SampleBatchUploadResult]:
        """Create a command with one seq per given protocol id or code."""
        seqs = [
            self.create_seq_for_upload(sample_id=self.sample_id, assembly_protocol_id=x)
            for x in seq_protocol_ids or []
        ]
        for code in seq_protocol_codes or []:
            seq = self.create_seq_for_upload(sample_id=self.sample_id)
            seq.protocol_id = NULL_ID
            seq.protocol_code = code
            seqs.append(seq)
        sample = self.create_sample_for_upload(sample_id=self.sample_id, seqs=seqs)
        cmd, batch_result = self.create_command_and_result_for_samples(sample)
        cmd.sample_batch.protocols = protocols
        return cmd, batch_result

    def verify(
        self, cmd: command.UploadSamplesCommand, batch_result: Any
    ) -> tuple[bool, list[Any]]:
        success = _verify_batch_protocols(
            self.batch_uploader, cmd, batch_result, self.uow
        )
        return success, self.batch_uploader.pending_link_objs.get(model.Protocol, [])


@pytest.mark.scenario_ids("TC-11-13-01")
class TestVerifyBatchProtocolsAccepted(BaseBatchProtocolTestCase):
    """New protocols of a known pipeline are accepted and become pending."""

    def test_no_protocols_reads_nothing(self) -> None:
        cmd, batch_result = self.create_command([])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == []
        self.service.repository.crud.assert_not_called()

    def test_new_protocol_with_anchor_becomes_pending(self) -> None:
        self.set_stored(_anchor())
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]
        assert not batch_result.has_errors()
        assert not batch_result.has_log_code("d4278ece")

    def test_protocol_referenced_by_code_is_not_reported_unreferenced(self) -> None:
        self.set_stored(_anchor())
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]
        assert not batch_result.has_log_code("d4278ece")

    def test_unreferenced_protocol_is_reported_and_still_pending(self) -> None:
        self.set_stored(_anchor())
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]
        self.assertHasLogCode(batch_result, "d4278ece")

    @pytest.mark.parametrize(
        "protocol_type, type_fields",
        [
            (enum.ProtocolType.ASSEMBLY, {}),
            (
                enum.ProtocolType.SEQ_CLASSIFICATION,
                {"seq_category_set_id": UUID(int=1)},
            ),
            (
                enum.ProtocolType.SEQ_PROFILE,
                {
                    "locus_set_id": UUID(int=2),
                    "seq_profile_type": enum.SeqProfileType.ALLELE,
                },
            ),
            (enum.ProtocolType.AST_PREDICTION, {}),
        ],
    )
    def test_anchor_with_equal_type_dependent_fields_is_accepted(
        self, protocol_type: enum.ProtocolType, type_fields: dict[str, Any]
    ) -> None:
        self.set_stored(_anchor(protocol_type=protocol_type, **type_fields))
        protocol = _batch_protocol(protocol_type=protocol_type, **type_fields)
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]

    def test_anchor_may_have_other_name_description_and_tag(self) -> None:
        self.set_stored(
            _anchor(name="Other name", description="Other", git_commit_tag="v1")
        )
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert success

    def test_same_commit_of_other_type_is_no_conflict(self) -> None:
        # The (type, git_commit_hash) uniqueness is per protocol type
        self.set_stored(
            _anchor(),
            _stored_protocol(
                code_prefix="JUNO_ASSEMBLY.QC",
                protocol_type=enum.ProtocolType.AST_PREDICTION,
            ),
        )
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]

    def test_user_none_is_forwarded(self) -> None:
        self.set_stored(_anchor())
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])
        cmd = cmd.model_copy(update={"user": None})

        success, _ = self.verify(cmd, batch_result)

        assert success
        assert all(
            x.args[1] is None for x in self.service.repository.crud.call_args_list
        )


@pytest.mark.scenario_ids("TC-11-13-01")
class TestVerifyBatchProtocolsAlreadyStored(BaseBatchProtocolTestCase):
    """A protocol that is already stored as the same protocol is skipped."""

    def test_identical_stored_protocol_is_skipped(self) -> None:
        protocol = _batch_protocol()
        self.set_stored(_anchor(), _stored_protocol())
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == []
        assert not batch_result.has_errors()
        self.assertHasLogCode(batch_result, "0f91a012")

    def test_stored_protocol_differing_in_uncompared_fields_is_skipped(self) -> None:
        protocol = _batch_protocol()
        self.set_stored(
            _stored_protocol(
                name="Filled in by refdata",
                description="Filled in by refdata",
                git_commit_tag="v2.0.0",
                props={"source": "refdata"},
            )
        )
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == []
        self.assertHasLogCode(batch_result, "0f91a012")

    def test_stored_protocol_needs_no_anchor(self) -> None:
        protocol = _batch_protocol()
        self.set_stored(_stored_protocol())
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert success
        assert not batch_result.has_log_code("97f7a4af")


@pytest.mark.scenario_ids("TC-11-13-01")
class TestVerifyBatchProtocolsConflicts(BaseBatchProtocolTestCase):
    """A stored protocol that matches but differs is a batch-level conflict."""

    def _assert_conflict(
        self, stored: model.Protocol, protocol: model.ProtocolForUpload
    ) -> None:
        self.set_stored(_anchor(), stored)
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "963202a5")
        assert batch_result.has_errors()
        assert not batch_result.samples[0].has_errors()

    def test_same_code_other_id(self) -> None:
        self._assert_conflict(_stored_protocol(id=uuid4()), _batch_protocol())

    def test_same_type_and_commit_other_code(self) -> None:
        self._assert_conflict(
            _stored_protocol(code_prefix="JUNO_ASSEMBLY_V2"), _batch_protocol()
        )

    def test_same_id_other_locus_set(self) -> None:
        profile_fields: dict[str, Any] = {
            "protocol_type": enum.ProtocolType.SEQ_PROFILE,
            "seq_profile_type": enum.SeqProfileType.ALLELE,
        }
        self._assert_conflict(
            _stored_protocol(locus_set_id=UUID(int=1), **profile_fields),
            _batch_protocol(locus_set_id=UUID(int=2), **profile_fields),
        )

    def test_same_id_other_repository(self) -> None:
        self._assert_conflict(
            _stored_protocol(git_repository_uri=_OTHER_REPO_URI), _batch_protocol()
        )

    def test_two_new_protocols_of_same_type_and_commit(self) -> None:
        self.set_stored(_anchor(), _anchor(code_prefix="JUNO_ASSEMBLY_V2"))
        protocol1 = _batch_protocol()
        protocol2 = _batch_protocol(code_prefix="JUNO_ASSEMBLY_V2")
        cmd, batch_result = self.create_command(
            [protocol1, protocol2], [protocol1.id, protocol2.id]
        )

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "963202a5")

    def test_one_conflict_keeps_all_protocols_out_of_pending(self) -> None:
        good = _batch_protocol(git_commit_hash="c" * 40)
        bad = _batch_protocol()
        self.set_stored(_anchor(), _stored_protocol(id=uuid4()))
        cmd, batch_result = self.create_command([good, bad], [good.id, bad.id])

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []


@pytest.mark.scenario_ids("TC-11-13-01")
class TestVerifyBatchProtocolsAnchor(BaseBatchProtocolTestCase):
    """A new protocol without a stored protocol of the same pipeline is rejected."""

    @pytest.mark.parametrize(
        "stored",
        [
            pytest.param([], id="nothing_stored"),
            pytest.param([_anchor(code_prefix="JUNO_ASM")], id="other_prefix"),
            pytest.param(
                [_anchor(git_repository_uri=_OTHER_REPO_URI)], id="other_repository"
            ),
            pytest.param(
                [_anchor(protocol_type=enum.ProtocolType.AST_PREDICTION)],
                id="other_type",
            ),
            pytest.param(
                [
                    _stored_protocol(
                        code=f"{_PREFIX}.FALLBACK_DEFAULT", git_commit_hash=None
                    )
                ],
                id="no_git_commit_hash",
            ),
        ],
    )
    def test_no_anchor_is_rejected(self, stored: list[model.Protocol]) -> None:
        self.set_stored(*stored)
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "97f7a4af")

    def test_anchor_with_other_locus_set_is_rejected(self) -> None:
        profile_fields: dict[str, Any] = {
            "protocol_type": enum.ProtocolType.SEQ_PROFILE,
            "seq_profile_type": enum.SeqProfileType.ALLELE,
        }
        self.set_stored(_anchor(locus_set_id=UUID(int=1), **profile_fields))
        protocol = _batch_protocol(locus_set_id=UUID(int=2), **profile_fields)
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert not success
        self.assertHasLogCode(batch_result, "97f7a4af")

    def test_anchor_with_other_seq_category_set_is_rejected(self) -> None:
        classification = enum.ProtocolType.SEQ_CLASSIFICATION
        self.set_stored(
            _anchor(protocol_type=classification, seq_category_set_id=UUID(int=1))
        )
        protocol = _batch_protocol(
            protocol_type=classification, seq_category_set_id=UUID(int=2)
        )
        cmd, batch_result = self.create_command([protocol])

        success, _ = self.verify(cmd, batch_result)

        assert not success
        self.assertHasLogCode(batch_result, "97f7a4af")


@pytest.mark.scenario_ids("TC-11-13-01")
class TestReadProtocols(BaseBatchProtocolTestCase):
    """_read_protocols reads stored protocols and takes pending ones from memory."""

    def test_without_pending_reads_all_ids(self) -> None:
        stored = _anchor()
        repository = self.set_stored(stored)

        protocols = _read_protocols(
            self.batch_uploader,
            self.uow,
            self.user.id,
            {stored.id},  # type: ignore[arg-type]
        )

        assert protocols == [stored]
        assert repository.calls == [(CrudOperation.READ_SOME, [stored.id])]

    def test_pending_ids_are_not_read(self) -> None:
        stored = _anchor()
        pending = _batch_protocol()
        repository = self.set_stored(stored)
        self.batch_uploader.pending_link_objs = {model.Protocol: [pending]}

        protocols = _read_protocols(
            self.batch_uploader,
            self.uow,
            self.user.id,
            {stored.id, pending.id},  # type: ignore[arg-type]
        )

        assert protocols == [stored, pending]
        assert repository.calls == [(CrudOperation.READ_SOME, [stored.id])]

    def test_only_pending_ids_read_nothing(self) -> None:
        pending = _batch_protocol()
        repository = self.set_stored()
        self.batch_uploader.pending_link_objs = {model.Protocol: [pending]}

        protocols = _read_protocols(
            self.batch_uploader, self.uow, self.user.id, [pending.id]
        )

        assert protocols == [pending]
        assert repository.calls == []

    def test_pending_not_asked_for_is_left_out(self) -> None:
        stored = _anchor()
        self.set_stored(stored)
        self.batch_uploader.pending_link_objs = {model.Protocol: [_batch_protocol()]}

        protocols = _read_protocols(
            self.batch_uploader,
            self.uow,
            self.user.id,
            [stored.id],  # type: ignore[list-item]
        )

        assert protocols == [stored]
