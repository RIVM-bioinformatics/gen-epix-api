"""Integration test: a sample upload registers new commit-derived protocols.

Runs UploadSamplesCommand against empty DICT and SQLite SEQDB apps, directly and over
HTTP. A batch protocol of a known pipeline is created in the same unit of work as the
samples that reference it; a dry run, a conflict or a missing anchor stores nothing.
Each test registers its own pipeline (a unique pipeline code), so the anchors of one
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


def _git_commit_hash() -> str:
    return (uuid4().hex + uuid4().hex)[:40]


def _pipeline_code() -> str:
    return f"PIPELINE_{uuid4().hex.upper()}"


@dataclass(frozen=True)
class LocusSet:
    """A stored locus set of one locus."""

    id: UUID
    code: str
    locus_id: UUID


@dataclass(frozen=True)
class Pipeline:
    """Reference data of one pipeline, registered by REFDATA_ADMIN (here: root)."""

    pipeline_code: str
    repo_uri: str
    locus_set: LocusSet
    assembly_anchor: model.Protocol
    profile_anchor: model.Protocol
    distance_protocol: model.Protocol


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


def _create_locus_set(env: Env) -> LocusSet:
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
                code=f"TEST.CGMLST_{uuid4().hex}",
                name=f"Locus set {uuid4().hex}",
                locus_ids=[locus.id],
            ),
        )
    )
    assert locus_set.id is not None
    return LocusSet(locus_set.id, locus_set.code, locus.id)


def _assembly_protocol(
    pipeline_code: str, git_commit_hash: str, repo_uri: str
) -> model.ProtocolForUpload:
    return model.ProtocolForUpload(
        pipeline_code=pipeline_code,
        protocol_type=enum.ProtocolType.ASSEMBLY,
        git_repository_uri=repo_uri,
        git_commit_hash=git_commit_hash,
    )


def _profile_protocol(
    pipeline_code: str, git_commit_hash: str, repo_uri: str, locus_set_code: str
) -> model.ProtocolForUpload:
    return model.ProtocolForUpload(
        pipeline_code=pipeline_code,
        protocol_type=enum.ProtocolType.SEQ_PROFILE,
        seq_profile_type=enum.SeqProfileType.ALLELE,
        locus_set_code=locus_set_code,
        git_repository_uri=repo_uri,
        git_commit_hash=git_commit_hash,
    )


def _new_assembly(pipeline: Pipeline) -> model.ProtocolForUpload:
    """A new commit of the pipeline's assembly protocol."""
    return _assembly_protocol(
        pipeline.pipeline_code, _git_commit_hash(), pipeline.repo_uri
    )


def _new_profile(
    pipeline: Pipeline, git_commit_hash: str | None = None
) -> model.ProtocolForUpload:
    """A new commit of the pipeline's profile protocol on its locus set."""
    return _profile_protocol(
        pipeline.pipeline_code,
        git_commit_hash or _git_commit_hash(),
        pipeline.repo_uri,
        pipeline.locus_set.code,
    )


def _to_stored(protocol: model.ProtocolForUpload, **update: Any) -> model.Protocol:
    """The protocol as refdata would store it, with its set ids filled in."""
    protocol_for_storage = protocol.model_copy(update={"name": protocol.code, **update})
    if "id" in update:
        return model.Protocol.model_validate(
            protocol_for_storage.model_dump(include=set(model.Protocol.model_fields))
        )
    return protocol_for_storage.to_protocol()


def _create_profile_anchor(
    env: Env, pipeline_code: str, repo_uri: str, locus_set: LocusSet
) -> model.Protocol:
    anchor = _profile_protocol(
        pipeline_code, _git_commit_hash(), repo_uri, locus_set.code
    )
    return _create_protocol(env, _to_stored(anchor, locus_set_id=locus_set.id))


@pytest.fixture
def pipeline(env: Env) -> Pipeline:
    pipeline_code = _pipeline_code()
    repo_uri = f"https://github.com/example/pipeline-{uuid4().hex}"
    locus_set = _create_locus_set(env)
    assembly_anchor = _create_protocol(
        env,
        _to_stored(_assembly_protocol(pipeline_code, _git_commit_hash(), repo_uri)),
    )
    profile_anchor = _create_profile_anchor(env, pipeline_code, repo_uri, locus_set)
    distance_protocol = _create_protocol(
        env,
        model.Protocol(
            code=f"SEQ_DISTANCE.{uuid4().hex}",
            protocol_type=enum.ProtocolType.SEQ_DISTANCE,
            seq_distance_type=enum.SeqDistanceType.ALLELE_HAMMING,
            locus_set_id=locus_set.id,
            is_integer_distance=True,
            max_stored_distance=100.0,
        ),
    )
    return Pipeline(
        pipeline_code,
        repo_uri,
        locus_set,
        assembly_anchor,
        profile_anchor,
        distance_protocol,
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


def _seq_sample(
    ref_data: SeqUploadRefData,
    protocol_id: UUID,
    protocol_code: str | None = None,
) -> model.SampleForUpload:
    return create_sample_for_upload(
        ref_data,
        f"protocol_{uuid4().hex[:8]}",
        {"protocol_id": protocol_id, "protocol_code": protocol_code},
    )


def _profile_sample(
    ref_data: SeqUploadRefData,
    protocol_id: UUID,
    allele: model.AlleleForUpload,
    protocol_code: str | None = None,
) -> model.SampleForUpload:
    assert allele.id is not None
    sample = create_sample_for_upload(ref_data, f"profile_{uuid4().hex[:8]}")
    sample.seq_profiles = [
        model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_id=protocol_id,
            protocol_code=protocol_code,
            seq_profile_type=enum.SeqProfileType.ALLELE,
            format=enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            allele_ids=[allele.id],
            content_hash=model.SeqProfile.get_allele_profile_hash([allele.id]),
        )
    ]
    return sample


def _allele(locus_set: LocusSet) -> model.AlleleForUpload:
    seq = "".join("ACGT"[int(x, 16) % 4] for x in uuid4().hex)
    return model.AlleleForUpload(
        seq=seq, seq_format=enum.SeqFormat.STR_DNA, locus_id=locus_set.locus_id
    )


@pytest.mark.scenario_ids("TC-11-13-01")
class TestNewProtocolIsRegistered:
    """A new commit of a known pipeline is stored with the samples that use it."""

    def test_protocol_and_sample_are_stored(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_assembly(pipeline)
        sample = _seq_sample(ref_data, protocol.id, protocol.code)

        batch_result = _upload(env, [sample], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.has_log_code("a04e0236")
        stored = _protocols_by_code(env, protocol.code)
        assert [x.id for x in stored] == [
            model.Protocol.derive_id(
                x.protocol_type,
                x.git_commit_hash,
                ref_seq_id=x.ref_seq_id,
                seq_category_set_id=x.seq_category_set_id,
                locus_set_id=x.locus_set_id,
                seq_profile_type=x.seq_profile_type,
                seq_distance_type=x.seq_distance_type,
            )
            for x in stored
        ]
        assert stored[0].code.startswith(f"{pipeline.pipeline_code}.ASSEMBLY.")
        assert stored[0].git_repository_uri == pipeline.repo_uri
        assert sample.sample is not None
        assert sample.sample.code in _stored_sample_codes(env)

    def test_child_may_reference_the_protocol_by_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_assembly(pipeline)
        sample = create_sample_for_upload(
            ref_data, f"by_code_{uuid4().hex[:8]}", {"protocol_code": protocol.code}
        )

        batch_result = _upload(env, [sample], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_renamed_repository_is_accepted(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        """The anchor is found by pipeline code; the repository URI is descriptive."""
        protocol = _assembly_protocol(
            pipeline.pipeline_code,
            _git_commit_hash(),
            f"https://github.com/example/renamed-{uuid4().hex}",
        )

        batch_result = _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_verify_only_stores_nothing(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_assembly(pipeline)
        sample = _seq_sample(ref_data, protocol.id, protocol.code)

        batch_result = _upload(env, [sample], [protocol], verify_only=True)

        assert not batch_result.has_errors()
        assert batch_result.status == EtlStatus.SKIPPED
        assert _protocols_by_code(env, protocol.code) == []
        assert sample.sample is not None
        assert sample.sample.code not in _stored_sample_codes(env)

    def test_same_protocol_again_is_skipped(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_assembly(pipeline)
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
        protocol = _new_assembly(pipeline)
        _create_protocol(env, _to_stored(protocol, description="From refdata"))

        batch_result = _upload(env, [_seq_sample(ref_data, protocol.id)], [protocol])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.has_log_code("0f91a012")
        stored = _protocols_by_code(env, protocol.code)
        assert [x.description for x in stored] == ["From refdata"]

    def test_refdata_update_after_upload_succeeds(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_assembly(pipeline)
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
        sample = _seq_sample(ref_data, protocol.id, protocol.code)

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
        protocol = _new_assembly(pipeline)
        _create_protocol(env, _to_stored(protocol, id=uuid4()))

        self._assert_rejected(env, ref_data, protocol, "963202a5", 1)

    def test_same_type_and_commit_other_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        git_commit_hash = _git_commit_hash()
        _create_protocol(
            env,
            _to_stored(
                _assembly_protocol(_pipeline_code(), git_commit_hash, pipeline.repo_uri)
            ),
        )
        protocol = _assembly_protocol(
            pipeline.pipeline_code, git_commit_hash, pipeline.repo_uri
        )

        self._assert_rejected(env, ref_data, protocol, "963202a5", 0)

    def test_same_code_other_locus_set(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_profile(pipeline)
        other_locus_set = _create_locus_set(env)
        _create_protocol(env, _to_stored(protocol, locus_set_id=other_locus_set.id))

        self._assert_rejected(env, ref_data, protocol, "963202a5", 1)

    def test_unknown_set_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _profile_protocol(
            pipeline.pipeline_code,
            _git_commit_hash(),
            pipeline.repo_uri,
            f"TEST.UNKNOWN_{uuid4().hex}",
        )

        self._assert_rejected(env, ref_data, protocol, "b318eb37", 0)

    def test_no_anchor_for_pipeline_code(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _assembly_protocol(
            _pipeline_code(), _git_commit_hash(), pipeline.repo_uri
        )

        self._assert_rejected(env, ref_data, protocol, "97f7a4af", 0)

    def test_no_anchor_on_locus_set(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        other_locus_set = _create_locus_set(env)
        protocol = _profile_protocol(
            pipeline.pipeline_code,
            _git_commit_hash(),
            pipeline.repo_uri,
            other_locus_set.code,
        )

        self._assert_rejected(env, ref_data, protocol, "97f7a4af", 0)


@pytest.mark.scenario_ids("TC-11-13-01")
class TestNewProfileProtocol:
    """A profile protocol that only the batch carries works for profiles and distances."""

    def test_profile_with_batch_protocol_is_stored(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        protocol = _new_profile(pipeline)
        allele = _allele(pipeline.locus_set)
        sample = _profile_sample(ref_data, protocol.id, allele, protocol.code)

        batch_result = _upload(env, [sample], [protocol], alleles=[allele])

        assert batch_result.status == EtlStatus.CREATED
        assert batch_result.samples[0].seq_profiles is not None
        assert batch_result.samples[0].seq_profiles[0].status == EtlStatus.CREATED
        stored = _protocols_by_code(env, protocol.code)
        assert [x.locus_set_id for x in stored] == [pipeline.locus_set.id]

    def test_one_commit_on_two_locus_sets(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        """One commit gives a protocol per locus set, e.g. a cgMLST and a wgMLST."""
        other_locus_set = _create_locus_set(env)
        _create_profile_anchor(
            env, pipeline.pipeline_code, pipeline.repo_uri, other_locus_set
        )
        git_commit_hash = _git_commit_hash()
        protocols = [
            _new_profile(pipeline, git_commit_hash),
            _profile_protocol(
                pipeline.pipeline_code,
                git_commit_hash,
                pipeline.repo_uri,
                other_locus_set.code,
            ),
        ]
        alleles = [_allele(pipeline.locus_set), _allele(other_locus_set)]
        samples = [
            _profile_sample(ref_data, x.id, y, x.code)
            for x, y in zip(protocols, alleles, strict=True)
        ]

        batch_result = _upload(env, samples, protocols, alleles=alleles)

        assert batch_result.status == EtlStatus.CREATED
        stored_protocols = [
            _protocols_by_code(env, protocol.code)[0] for protocol in protocols
        ]
        assert stored_protocols[0].id != stored_protocols[1].id
        assert [protocol.locus_set_id for protocol in stored_protocols] == [
            pipeline.locus_set.id,
            other_locus_set.id,
        ]

    def test_distance_update_covers_the_new_protocol(
        self, env: Env, ref_data: SeqUploadRefData, pipeline: Pipeline
    ) -> None:
        assert pipeline.profile_anchor.id is not None
        anchor_allele = _allele(pipeline.locus_set)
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
        protocol = _new_profile(pipeline)
        allele = _allele(pipeline.locus_set)

        second = _upload(
            env,
            [_profile_sample(ref_data, protocol.id, allele, protocol.code)],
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
        protocol = _new_assembly(pipeline)

        batch_result = _upload(
            env, [_seq_sample(ref_data, protocol.id)], [protocol], user=org_user
        )

        assert batch_result.status == EtlStatus.CREATED
        assert len(_protocols_by_code(env, protocol.code)) == 1

    def test_protocol_crud_create_is_refused(
        self, env: Env, pipeline: Pipeline, org_user: model.User
    ) -> None:
        protocol = _to_stored(_new_assembly(pipeline))

        with pytest.raises(UnauthorizedAuthError):
            env.app.handle(
                command.ProtocolCrudCommand(
                    user=org_user,
                    operation=CrudOperation.CREATE_ONE,
                    objs=protocol,
                )
            )
        assert _protocols_by_code(env, protocol.code) == []
