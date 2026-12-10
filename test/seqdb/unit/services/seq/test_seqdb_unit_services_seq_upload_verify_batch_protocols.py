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
_OTHER_REPO_URI = "https://github.com/example/renamed-assembly"
_PIPELINE = "JUNO_ASSEMBLY"
_ANCHOR_HASH = "a" * 40
_NEW_HASH = "b" * 40
# The stored sets, by code
_SET_IDS: dict[str, UUID] = {"SET.ONE": UUID(int=1), "SET.TWO": UUID(int=2)}
_PROFILE: dict[str, Any] = {
    "protocol_type": enum.ProtocolType.SEQ_PROFILE,
    "seq_profile_type": enum.SeqProfileType.ALLELE,
}


class FakeProtocolRepository:
    """In-memory protocol and set store standing in for repository.crud and
    repository.read_fields."""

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

    @staticmethod
    def read_fields(
        uow: Any,
        user_id: UUID | None,
        model_class: type[model.Model],
        field_names: list[str],
        filter: Any = None,
        **kwargs: Any,
    ) -> list[tuple[UUID, str]]:
        assert field_names == ["id", "code"]
        return [(y, x) for x, y in _SET_IDS.items() if x in filter.members]


def _protocol_fields(
    pipeline_code: str = _PIPELINE,
    git_commit_hash: str | None = _NEW_HASH,
    set_code: str | None = "SET.ONE",
    **overrides: Any,
) -> dict[str, Any]:
    """Return the fields of a batch protocol; set_code is used when its type has a set."""
    protocol_type = overrides.get("protocol_type", enum.ProtocolType.ASSEMBLY)
    set_field = model.Protocol.get_set_field(
        protocol_type, overrides.get("seq_profile_type")
    )
    fields: dict[str, Any] = {
        "pipeline_code": pipeline_code,
        "name": f"{pipeline_code}.{git_commit_hash}",
        "protocol_type": protocol_type,
        "git_repository_uri": _REPO_URI,
        "git_commit_hash": git_commit_hash,
    }
    if set_field is not None:
        fields[model.ProtocolForUpload.SET_CODE_FIELDS[set_field]] = set_code
    fields.update(overrides)
    return fields


def _batch_protocol(**kwargs: Any) -> model.ProtocolForUpload:
    return model.ProtocolForUpload(**_protocol_fields(**kwargs))


def _stored_protocol(**kwargs: Any) -> model.Protocol:
    """Return a stored protocol: derived code and id, set ids instead of set codes."""
    fields = _protocol_fields(**kwargs)
    pipeline_code = fields.pop("pipeline_code")
    set_code: str | None = None
    for set_id_field, set_code_field in model.ProtocolForUpload.SET_CODE_FIELDS.items():
        code = fields.pop(set_code_field, None)
        if code is not None:
            set_code = code
            fields.setdefault(set_id_field, _SET_IDS[code])
    fields.setdefault(
        "code",
        model.Protocol.derive_code(
            pipeline_code,
            fields["protocol_type"],
            set_code,
            fields["git_commit_hash"] or model.Protocol.FALLBACK_VERSION,
        ),
    )
    if "id" not in fields:
        if fields["git_commit_hash"] is None:
            fields["id"] = uuid4()
        else:
            fields["id"] = model.Protocol.derive_id(
                fields["protocol_type"],
                fields["git_commit_hash"],
                ref_seq_id=fields.get("ref_seq_id"),
                seq_category_set_id=fields.get("seq_category_set_id"),
                locus_set_id=fields.get("locus_set_id"),
                seq_profile_type=fields.get("seq_profile_type"),
                seq_distance_type=fields.get("seq_distance_type"),
            )
    return model.Protocol(**fields)


def _anchor(**kwargs: Any) -> model.Protocol:
    return _stored_protocol(git_commit_hash=_ANCHOR_HASH, **kwargs)


class BaseBatchProtocolTestCase(BaseUploadTestCase):
    """Upload test case with an in-memory protocol store."""

    def set_stored(self, *protocols: model.Protocol) -> FakeProtocolRepository:
        repository = FakeProtocolRepository(list(protocols))
        self.service.repository.crud.side_effect = repository.crud
        self.service.repository.read_fields.side_effect = repository.read_fields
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
    """New protocols of a known pipeline and set are accepted and become pending."""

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
        "type_fields, set_id_field",
        [
            ({"protocol_type": enum.ProtocolType.ASSEMBLY}, None),
            (
                {"protocol_type": enum.ProtocolType.SEQ_CLASSIFICATION},
                "seq_category_set_id",
            ),
            (_PROFILE, "locus_set_id"),
            (
                {
                    "protocol_type": enum.ProtocolType.SEQ_PROFILE,
                    "seq_profile_type": enum.SeqProfileType.SNP,
                },
                "ref_seq_id",
            ),
            ({"protocol_type": enum.ProtocolType.AST_PREDICTION}, None),
        ],
    )
    def test_set_code_resolved_and_anchor_accepted(
        self, type_fields: dict[str, Any], set_id_field: str | None
    ) -> None:
        self.set_stored(_anchor(**type_fields))
        protocol = _batch_protocol(**type_fields)
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [protocol]
        if set_id_field is not None:
            assert getattr(protocol, set_id_field) == _SET_IDS["SET.ONE"]
        assert protocol.id == protocol.get_derived_id()

    def test_same_commit_on_two_sets_is_accepted(self) -> None:
        # One commit gives one protocol per set, as SeqSphere's profiles do
        self.set_stored(
            _anchor(set_code="SET.ONE", **_PROFILE),
            _anchor(set_code="SET.TWO", **_PROFILE),
        )
        one = _batch_protocol(set_code="SET.ONE", **_PROFILE)
        two = _batch_protocol(set_code="SET.TWO", **_PROFILE)
        cmd, batch_result = self.create_command(
            [one, two], seq_protocol_codes=[one.code, two.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert success
        assert pending == [one, two]

    def test_anchor_may_have_other_name_description_tag_and_repository(self) -> None:
        self.set_stored(
            _anchor(
                name="Other name",
                description="Other",
                git_commit_tag="v1",
                git_repository_uri=_OTHER_REPO_URI,
            )
        )
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert success

    def test_same_commit_of_other_type_is_no_conflict(self) -> None:
        self.set_stored(
            _anchor(),
            _stored_protocol(protocol_type=enum.ProtocolType.AST_PREDICTION),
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
class TestVerifyBatchProtocolsSetCodes(BaseBatchProtocolTestCase):
    """A set code that names no stored set is a batch-level error."""

    def test_unknown_set_code_is_rejected(self) -> None:
        self.set_stored(_anchor(**_PROFILE))
        protocol = _batch_protocol(set_code="SET.UNKNOWN", **_PROFILE)
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "b318eb37")

    def test_set_id_of_other_set_is_rejected(self) -> None:
        self.set_stored(_anchor(**_PROFILE))
        protocol = _batch_protocol(locus_set_id=_SET_IDS["SET.TWO"], **_PROFILE)
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert not success
        self.assertHasLogCode(batch_result, "b318eb37")

    def test_matching_set_id_is_accepted(self) -> None:
        self.set_stored(_anchor(**_PROFILE))
        protocol = _batch_protocol(locus_set_id=_SET_IDS["SET.ONE"], **_PROFILE)
        cmd, batch_result = self.create_command([protocol], [protocol.id])

        success, _ = self.verify(cmd, batch_result)

        assert success

    def test_incorrect_id_is_rejected_after_set_id_resolution(self) -> None:
        self.set_stored(_anchor(**_PROFILE))
        protocol = _batch_protocol(id=uuid4(), **_PROFILE)
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "963202a5")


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
                git_repository_uri=_OTHER_REPO_URI,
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
    """A stored protocol that matches by id, code or commit key but differs is a
    conflict."""

    def _assert_conflict(
        self, stored: model.Protocol, protocol: model.ProtocolForUpload
    ) -> None:
        self.set_stored(_anchor(**_PROFILE), stored)
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "963202a5")
        assert batch_result.has_errors()
        assert not batch_result.samples[0].has_errors()

    def test_same_code_other_id(self) -> None:
        self._assert_conflict(
            _stored_protocol(id=uuid4(), **_PROFILE), _batch_protocol(**_PROFILE)
        )

    def test_same_code_other_locus_set(self) -> None:
        self._assert_conflict(
            _stored_protocol(locus_set_id=_SET_IDS["SET.TWO"], **_PROFILE),
            _batch_protocol(**_PROFILE),
        )

    def test_same_code_other_profile_type(self) -> None:
        protocol = _batch_protocol(**_PROFILE)
        self._assert_conflict(
            _stored_protocol(
                code=protocol.code,
                protocol_type=enum.ProtocolType.SEQ_PROFILE,
                seq_profile_type=enum.SeqProfileType.MLVA,
            ),
            protocol,
        )

    def test_same_commit_and_set_of_other_pipeline(self) -> None:
        """Protocol CRUD allows one protocol per type, commit and set."""
        self._assert_conflict(
            _stored_protocol(pipeline_code="OTHER_PIPELINE", **_PROFILE),
            _batch_protocol(**_PROFILE),
        )

    def test_same_commit_and_set_twice_in_batch(self) -> None:
        self.set_stored(_anchor(**_PROFILE), _anchor(pipeline_code="OTHER", **_PROFILE))
        protocols = [
            _batch_protocol(**_PROFILE),
            _batch_protocol(pipeline_code="OTHER", **_PROFILE),
        ]
        cmd, batch_result = self.create_command(
            protocols, seq_protocol_codes=[x.code for x in protocols]
        )

        success, pending = self.verify(cmd, batch_result)

        assert not success
        assert pending == []
        self.assertHasLogCode(batch_result, "963202a5")

    def test_same_new_protocol_twice(self) -> None:
        self.set_stored(_anchor())
        protocol = _batch_protocol()
        cmd, batch_result = self.create_command([protocol, protocol], [protocol.id])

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
    """A new protocol without a stored protocol of the same pipeline and set is
    rejected."""

    @pytest.mark.parametrize(
        "stored",
        [
            pytest.param([], id="nothing_stored"),
            pytest.param([_anchor(pipeline_code="JUNO_ASM")], id="other_pipeline"),
            pytest.param(
                [_anchor(pipeline_code="X_JUNO_ASSEMBLY")],
                id="pipeline_code_containing_it",
            ),
            pytest.param(
                [_anchor(protocol_type=enum.ProtocolType.AST_PREDICTION)],
                id="other_type",
            ),
            pytest.param(
                [_stored_protocol(git_commit_hash=None)], id="no_git_commit_hash"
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
        self.set_stored(_anchor(set_code="SET.ONE", **_PROFILE))
        protocol = _batch_protocol(set_code="SET.TWO", **_PROFILE)
        cmd, batch_result = self.create_command(
            [protocol], seq_protocol_codes=[protocol.code]
        )

        success, _ = self.verify(cmd, batch_result)

        assert not success
        self.assertHasLogCode(batch_result, "97f7a4af")

    def test_anchor_with_other_seq_category_set_is_rejected(self) -> None:
        classification = enum.ProtocolType.SEQ_CLASSIFICATION
        self.set_stored(_anchor(protocol_type=classification, set_code="SET.ONE"))
        protocol = _batch_protocol(protocol_type=classification, set_code="SET.TWO")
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
