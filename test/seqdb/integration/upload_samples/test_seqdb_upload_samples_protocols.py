"""Integration test: a sample upload registers new commit-derived protocols.

Runs UploadSamplesCommand against empty DICT and SQLite SEQDB apps, directly and over
HTTP. A batch protocol of a known pipeline is created in the same unit of work as the
samples that reference it; a dry run, a conflict or a missing anchor stores nothing.
Each test registers its own pipeline (a unique repository URI), so the anchors of one
test never serve another in the package-scoped app.
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest

from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation, OnException
from gen_epix.fastapp.exc import UnauthorizedAuthError
from gen_epix.seqdb.domain import command, enum, model
from test.seqdb.integration.upload_samples.ref_data import (
    SeqUploadRefData,
    create_sample_for_upload,
)
from test.seqdb.seqdb_test_client import SeqdbTestClient as Env

_ASSEMBLY_PREFIX = "JUNO_ASSEMBLY"
_PROFILE_PREFIX = "JUNO_WGMLST.SALM.CGMLST"


def _git_commit_hash() -> str:
    return (uuid4().hex + uuid4().hex)[:40]


@dataclass(frozen=True)
class Pipeline:
    """Reference data of one pipeline, registered by REFDATA_ADMIN (here: root)."""

    repo_uri: str
    assembly_anchor: model.Protocol
    profile_anchor: model.Protocol
    distance_protocol: model.Protocol
    locus_id: UUID
    locus_set_id: UUID


def _create_protocol(env: Env, protocol: model.Protocol) -> model.Protocol:
    created: model.Protocol = env.app.handle(
        command.ProtocolCrudCommand(
            user=env.get_root_user(),
            operation=CrudOperation.CREATE_ONE,
            objs=protocol,
            on_id_set=OnException.IGNORE,
        )
    )
    return created


def _create_locus_set(env: Env) -> tuple[UUID, UUID]:
    user = env.get_root_user()
    locus: model.Locus = env.app.handle(
        command.LocusCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.Locus(code=f"locus_{uuid4().hex}"),
        )
    )
    assert locus.id is not None
    locus_set: model.LocusSet = env.app.handle(
        command.LocusSetCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.LocusSet(
                code=f"locus_set_{uuid4().hex}",
                name=f"Locus set {uuid4().hex}",
                locus_ids=[locus.id],
            ),
        )
    )
    assert locus_set.id is not None
    return locus.id, locus_set.id


def _commit_fields(
    prefix: str, git_commit_hash: str, repo_uri: str, **fields: Any
) -> dict[str, Any]:
    return {
        "code": f"{prefix}.{git_commit_hash}",
        "name": f"{prefix}.{git_commit_hash}",
        "git_repository_uri": repo_uri,
        "git_commit_hash": git_commit_hash,
        **fields,
    }


def _assembly_fields(pipeline: Pipeline, git_commit_hash: str) -> dict[str, Any]:
    return _commit_fields(
        _ASSEMBLY_PREFIX,
        git_commit_hash,
        pipeline.repo_uri,
        protocol_type=enum.ProtocolType.ASSEMBLY,
    )


def _profile_fields(
    pipeline: Pipeline, git_commit_hash: str, locus_set_id: UUID | None = None
) -> dict[str, Any]:
    return _commit_fields(
        _PROFILE_PREFIX,
        git_commit_hash,
        pipeline.repo_uri,
        protocol_type=enum.ProtocolType.SEQ_PROFILE,
        seq_profile_type=enum.SeqProfileType.ALLELE,
        locus_set_id=locus_set_id or pipeline.locus_set_id,
    )


@pytest.fixture
def pipeline(env: Env) -> Pipeline:
    repo_uri = f"https://github.com/example/pipeline-{uuid4().hex}"
    locus_id, locus_set_id = _create_locus_set(env)
    pipeline = Pipeline(repo_uri, None, None, None, locus_id, locus_set_id)  # type: ignore[arg-type]
    assembly_anchor = _create_protocol(
        env, model.Protocol(**_assembly_fields(pipeline, _git_commit_hash()))
    )
    profile_anchor = _create_protocol(
        env, model.Protocol(**_profile_fields(pipeline, _git_commit_hash()))
    )
    distance_protocol = _create_protocol(
        env,
        model.Protocol(
            code=f"SEQ_DISTANCE.{uuid4().hex}",
            protocol_type=enum.ProtocolType.SEQ_DISTANCE,
            seq_distance_type=enum.SeqDistanceType.ALLELE_HAMMING,
            locus_set_id=locus_set_id,
            is_integer_distance=True,
            max_stored_distance=100.0,
        ),
    )
    return Pipeline(
        repo_uri,
        assembly_anchor,
        profile_anchor,
        distance_protocol,
        locus_id,
        locus_set_id,
    )


@pytest.fixture(scope="package")
def org_user(env: Env, ref_data: SeqUploadRefData) -> model.User:
    """An ORG_USER, who may upload samples but not create protocols.

    Depends on ref_data, which registers the root user with the test client.
    """
    root_user = env.get_root_user()
    env.create_organization(root_user, "org90")
    return env.invite_and_register_user(root_user, "org_user90_1")


def _upload(
    env: Env,
    samples: list[model.SampleForUpload],
    protocols: list[model.ProtocolForUpload] | None,
    alleles: list[model.AlleleForUpload] | None = None,
    user: model.User | None = None,
    **kwargs: Any,
) -> model.SampleBatchUploadResult:
    kwargs.setdefault("calculate_distances", False)
    return env.handle(  # type: ignore[no-any-return]
        command.UploadSamplesCommand(
            user=user or env.get_root_user(),
            sample_batch=model.SampleBatchForUpload(
                samples=samples, alleles=alleles or [], protocols=protocols
            ),
            **kwargs,
        )
    )


def _read_protocols(env: Env) -> list[model.Protocol]:
    return env.app.handle(  # type: ignore[no-any-return]
        command.ProtocolCrudCommand(
            user=env.get_root_user(), operation=CrudOperation.READ_ALL
        )
    )


def _protocols_by_code(env: Env, code: str) -> list[model.Protocol]:
    return [x for x in _read_protocols(env) if x.code == code]


def _stored_sample_codes(env: Env) -> set[str]:
    samples: list[model.Sample] = env.app.handle(
        command.SampleCrudCommand(
            user=env.get_root_user(), operation=CrudOperation.READ_ALL
        )
    )
    return {x.code for x in samples if x.code is not None}


def _seq_sample(ref_data: SeqUploadRefData, protocol_id: UUID) -> model.SampleForUpload:
    return create_sample_for_upload(
        ref_data, f"protocol_{uuid4().hex[:8]}", {"protocol_id": protocol_id}
    )


def _profile_sample(
    ref_data: SeqUploadRefData, protocol_id: UUID, allele: model.AlleleForUpload
) -> model.SampleForUpload:
    assert allele.id is not None
    sample = create_sample_for_upload(ref_data, f"profile_{uuid4().hex[:8]}")
    sample.seq_profiles = [
        model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_id=protocol_id,
            seq_profile_type=enum.SeqProfileType.ALLELE,
            format=enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            allele_ids=[allele.id],
            content_hash=model.SeqProfile.get_allele_profile_hash([allele.id]),
        )
    ]
    return sample


def _allele(pipeline: Pipeline) -> model.AlleleForUpload:
    seq = "".join("ACGT"[int(x, 16) % 4] for x in uuid4().hex)
    return model.AlleleForUpload(
        seq=seq, seq_format=enum.SeqFormat.STR_DNA, locus_id=pipeline.locus_id
    )


@pytest.mark.scenario_ids("TC-11-13-01")
class TestNewProtocolIsRegistered:
    """A new commit of a known pipeline is stored with the samples that use it."""

    def test_protocol_and_sample_are_stored(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )
        sample = _seq_sample(ref_data, protocol.id)

        batch_result = _upload(env, [sample], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.has_log_code("a04e0236")
        stored = _protocols_by_code(env, protocol.code)
        assert [x.id for x in stored] == [model.Protocol.derive_id(protocol.code)]
        assert stored[0].git_repository_uri == pipeline.repo_uri
        assert sample.sample is not None
        assert sample.sample.code in _stored_sample_codes(env)

    def test_child_may_reference_the_protocol_by_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )
        sample = create_sample_for_upload(
            ref_data, f"by_code_{uuid4().hex[:8]}", {"protocol_code": protocol.code}
        )

        batch_result = _upload(env, [sample], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_verify_only_stores_nothing(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )
        sample = _seq_sample(ref_data, protocol.id)

        batch_result = _upload(env, [sample], [protocol], verify_only=True)

        assert not batch_result.has_errors()
        assert batch_result.status == EtlStatus.SKIPPED
        assert _protocols_by_code(env, protocol.code) == []
        assert sample.sample is not None
        assert sample.sample.code not in _stored_sample_codes(env)

    def test_same_protocol_again_is_skipped(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )
        first = _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])
        assert first.status == EtlStatus.CREATED

        second = _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])

        assert second.status == EtlStatus.CREATED
        assert second.has_log_code("0f91a012")
        assert not second.has_errors()
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_stored_protocol_filled_in_by_refdata_is_kept(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        fields = _assembly_fields(pipeline, _git_commit_hash())
        protocol = model.ProtocolForUpload(**fields)
        _create_protocol(
            env,
            model.Protocol(id=protocol.id, **{**fields, "description": "From refdata"}),
        )

        batch_result = _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.has_log_code("0f91a012")
        stored = _protocols_by_code(env, protocol.code)
        assert [x.description for x in stored] == ["From refdata"]

    def test_refdata_update_after_upload_succeeds(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )
        _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])
        stored = _protocols_by_code(env, protocol.code)[0]

        env.app.handle(
            command.ProtocolCrudCommand(
                user=env.get_root_user(),
                operation=CrudOperation.UPDATE_ONE,
                objs=stored.model_copy(update={"description": "Filled in later"}),
            )
        )

        stored = _protocols_by_code(env, protocol.code)[0]
        assert stored.description == "Filled in later"
        assert stored.id == protocol.id


@pytest.mark.scenario_ids("TC-11-13-01")
class TestRejectedProtocolStoresNothing:
    """A conflicting or unanchored batch protocol fails the whole batch."""

    def _assert_rejected(
        self,
        env: Env,
        ref_data: SeqUploadRefData,
        protocol: model.ProtocolForUpload,
        code: str,
        n_stored_before: int,
    ) -> None:
        good_sample = _seq_sample(ref_data, ref_data.assembly_protocol_id)
        sample = _seq_sample(ref_data, protocol.id)

        batch_result = _upload(
            env,
            [good_sample, sample],
            [protocol],
            fail_batch_on_item_error=False,  # type: ignore[call-arg]
        )

        assert batch_result.status == EtlStatus.FAILED
        assert batch_result.has_log_code(code)
        assert len(_protocols_by_code(env, protocol.code)) == n_stored_before
        stored_codes = _stored_sample_codes(env)
        assert good_sample.sample is not None
        assert sample.sample is not None
        assert good_sample.sample.code not in stored_codes
        assert sample.sample.code not in stored_codes

    def test_same_code_other_id(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        fields = _assembly_fields(pipeline, _git_commit_hash())
        _create_protocol(env, model.Protocol(**fields))
        protocol = model.ProtocolForUpload(**fields)

        self._assert_rejected(env, ref_data, protocol, "963202a5", 1)

    def test_same_type_and_commit_other_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        git_commit_hash = _git_commit_hash()
        _create_protocol(
            env,
            model.Protocol(
                **_commit_fields(
                    "JUNO_ASSEMBLY_V2",
                    git_commit_hash,
                    pipeline.repo_uri,
                    protocol_type=enum.ProtocolType.ASSEMBLY,
                )
            ),
        )
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, git_commit_hash)
        )

        self._assert_rejected(env, ref_data, protocol, "963202a5", 0)

    def test_same_id_other_locus_set(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        git_commit_hash = _git_commit_hash()
        _, other_locus_set_id = _create_locus_set(env)
        stored_fields = _profile_fields(pipeline, git_commit_hash, other_locus_set_id)
        _create_protocol(
            env,
            model.Protocol(
                id=model.Protocol.derive_id(stored_fields["code"]), **stored_fields
            ),
        )
        protocol = model.ProtocolForUpload(**_profile_fields(pipeline, git_commit_hash))

        self._assert_rejected(env, ref_data, protocol, "963202a5", 1)

    def test_no_anchor_in_repository(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_commit_fields(
                _ASSEMBLY_PREFIX,
                _git_commit_hash(),
                f"https://github.com/example/unknown-{uuid4().hex}",
                protocol_type=enum.ProtocolType.ASSEMBLY,
            )
        )

        self._assert_rejected(env, ref_data, protocol, "97f7a4af", 0)

    def test_other_code_prefix(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_commit_fields(
                "JUNO_ASSEMBLY_NEW",
                _git_commit_hash(),
                pipeline.repo_uri,
                protocol_type=enum.ProtocolType.ASSEMBLY,
            )
        )

        self._assert_rejected(env, ref_data, protocol, "97f7a4af", 0)

    def test_anchor_with_other_locus_set(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        _, other_locus_set_id = _create_locus_set(env)
        protocol = model.ProtocolForUpload(
            **_profile_fields(pipeline, _git_commit_hash(), other_locus_set_id)
        )

        self._assert_rejected(env, ref_data, protocol, "97f7a4af", 0)


@pytest.mark.scenario_ids("TC-11-13-01")
class TestNewProfileProtocol:
    """A profile protocol that only the batch carries works for profiles and distances."""

    def test_profile_with_batch_protocol_is_stored(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_profile_fields(pipeline, _git_commit_hash())
        )
        allele = _allele(pipeline)
        sample = _profile_sample(ref_data, protocol.id, allele)

        batch_result = _upload(env, [sample], [protocol], alleles=[allele])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.samples[0].seq_profiles is not None
        assert batch_result.samples[0].seq_profiles[0].status == EtlStatus.CREATED

    def test_distance_update_covers_the_new_protocol(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        assert pipeline.profile_anchor.id is not None
        anchor_allele = _allele(pipeline)
        first = _upload(
            env,
            [_profile_sample(ref_data, pipeline.profile_anchor.id, anchor_allele)],
            None,
            alleles=[anchor_allele],
            calculate_distances=True,
        )
        assert first.status == EtlStatus.CREATED
        assert first.samples[0].seq_profiles is not None
        anchor_profile_id = first.samples[0].seq_profiles[0].id
        protocol = model.ProtocolForUpload(
            **_profile_fields(pipeline, _git_commit_hash())
        )
        allele = _allele(pipeline)

        second = _upload(
            env,
            [_profile_sample(ref_data, protocol.id, allele)],
            [protocol],
            alleles=[allele],
            calculate_distances=True,
        )

        assert second.status == EtlStatus.CREATED
        assert second.samples[0].seq_profiles is not None
        new_profile_id = second.samples[0].seq_profiles[0].id
        seq_distances: list[model.SeqDistance] = env.app.handle(
            command.SeqDistanceCrudCommand(
                user=env.get_root_user(), operation=CrudOperation.READ_ALL
            )
        )
        new_distances = [
            x
            for x in seq_distances
            if x.protocol_id == pipeline.distance_protocol.id
            and x.seq_profile_id == new_profile_id
        ]
        assert len(new_distances) == 1
        assert anchor_profile_id in new_distances[0].get_profile_distance_map()


@pytest.mark.scenario_ids("TC-11-13-01")
class TestOrgUserRegistersProtocol:
    """An ORG_USER registers commit protocols only through the upload.

    Authorization is unchanged: the upload is still only checked for
    UploadSamplesCommand in the BEFORE phase, and the protocol CRUD command still
    requires REFDATA_ADMIN.
    """

    def test_upload_with_protocol_succeeds(
        self,
        env: Env,
        ref_data: SeqUploadRefData,
        pipeline: Pipeline,
        org_user: model.User,
    ) -> None:
        protocol = model.ProtocolForUpload(
            **_assembly_fields(pipeline, _git_commit_hash())
        )

        batch_result = _upload(
            env, [_seq_sample(ref_data, protocol.id)], [protocol], user=org_user
        )

        assert batch_result.status == EtlStatus.CREATED
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_protocol_crud_create_is_refused(
        self, env: Env, pipeline: Pipeline, org_user: model.User
    ) -> None:
        protocol = model.Protocol(**_assembly_fields(pipeline, _git_commit_hash()))

        with pytest.raises(UnauthorizedAuthError):
            env.app.handle(
                command.ProtocolCrudCommand(
                    user=org_user,
                    operation=CrudOperation.CREATE_ONE,
                    objs=protocol,
                )
            )
        assert _protocols_by_code(env, protocol.code) == []
