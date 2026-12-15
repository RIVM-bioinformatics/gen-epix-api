"""Integration test: a sample upload refers to loci and categories by code.

Runs UploadSamplesCommand against empty DICT and SQLite SEQDB apps, directly and over
HTTP. An allele profile is keyed by locus code, with its locus code map given by code
and its alleles without a locus: SEQDB resolves both. A classification gives its
category by code: an unknown code fails the classification and its sample, unless the
classification says to skip it.
"""

from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.seqdb.domain import command, enum, model
from test.seqdb.integration.upload_samples.ref_data import (
    SeqUploadRefData,
    create_sample_for_upload,
)
from test.seqdb.seqdb_test_client import SeqdbTestClient as Env


@dataclass(frozen=True)
class LocusScheme:
    """A stored locus set of two loci, a code map covering it, and its protocol."""

    locus_codes: tuple[str, str]
    locus_ids: tuple[UUID, UUID]
    locus_code_map_code: str
    protocol_id: UUID


@dataclass(frozen=True)
class Classifier:
    """A stored classification protocol with one category in its set."""

    protocol_id: UUID
    category_id: UUID
    category_code: str


def _create_locus_scheme(env: Env, map_all_loci: bool = True) -> LocusScheme:
    """Store two loci, a locus set and protocol on them, and a locus code map.

    Args:
        env: The test client.
        map_all_loci: Whether the code map has both loci; if False, only the first.
    """
    user = env.get_root_user()
    locus_codes = (f"L1_{uuid4().hex}", f"L2_{uuid4().hex}")
    loci: list[model.Locus] = [
        env.app.handle(
            command.LocusCrudCommand(
                user=user,
                operation=CrudOperation.CREATE_ONE,
                objs=model.Locus(code=x),
            )
        )
        for x in locus_codes
    ]
    locus_ids = (loci[0].id, loci[1].id)
    assert locus_ids[0] is not None and locus_ids[1] is not None
    locus_set: model.LocusSet = env.app.handle(
        command.LocusSetCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.LocusSet(
                code=f"locus_set_{uuid4().hex}",
                name=f"Locus set {uuid4().hex}",
                locus_ids=list(locus_ids),
            ),
        )
    )
    code_map = {locus_codes[0]: locus_ids[0]}
    if map_all_loci:
        code_map[locus_codes[1]] = locus_ids[1]
    locus_code_map: model.LocusCodeMap = env.app.handle(
        command.LocusCodeMapCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.LocusCodeMap(code=f"MAP_{uuid4().hex}", code_map=code_map),
        )
    )
    protocol: model.Protocol = env.app.handle(
        command.ProtocolCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.Protocol(
                code=f"allele_protocol_{uuid4().hex}",
                protocol_type=enum.ProtocolType.SEQ_PROFILE,
                seq_profile_type=enum.SeqProfileType.ALLELE,
                locus_set_id=locus_set.id,
            ),
        )
    )
    assert protocol.id is not None
    return LocusScheme(locus_codes, locus_ids, locus_code_map.code, protocol.id)


@pytest.fixture(scope="package")
def classifier(env: Env, ref_data: SeqUploadRefData) -> Classifier:
    """A classification protocol and one category of its set.

    Depends on ref_data, which registers the root user with the test client.
    """
    user = env.get_root_user()
    protocol = env.create_seq_classification_protocol(
        user, f"classification_{uuid4().hex}"
    )
    assert protocol.id is not None and protocol.seq_category_set_id is not None
    category_code = f"CATEGORY_{uuid4().hex.upper()}"
    category: model.SeqCategory = env.app.handle(
        command.SeqCategoryCrudCommand(
            user=user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.SeqCategory(
                code=category_code,
                name=category_code.lower(),
                seq_category_set_id=protocol.seq_category_set_id,
            ),
        )
    )
    assert category.id is not None
    return Classifier(protocol.id, category.id, category_code)


def _upload(
    env: Env,
    samples: list[model.SampleForUpload],
    alleles: list[model.AlleleForUpload] | None = None,
) -> model.SampleBatchUploadResult:
    # As lsp-data uploads: a failed sample does not stop the others
    return env.handle(  # type: ignore[no-any-return]
        command.UploadSamplesCommand(
            user=env.get_root_user(),
            sample_batch=model.SampleBatchForUpload(
                samples=samples, alleles=alleles or []
            ),
            calculate_distances=False,
            fail_batch_on_item_error=False,
        )
    )


def _allele(seq: str) -> model.AlleleForUpload:
    """An allele without a locus, which SEQDB derives from the profile."""
    return model.AlleleForUpload(
        seq=seq, seq_format=enum.SeqFormat.STR_DNA, locus_id=NULL_ID
    )


def _profile_sample(
    ref_data: SeqUploadRefData,
    scheme: LocusScheme,
    locus_allele_id_map: dict[str, UUID],
) -> model.SampleForUpload:
    sample = create_sample_for_upload(ref_data)
    sample.seq_profiles = [
        model.SeqProfileForUpload(  # type: ignore[call-arg]
            protocol_id=scheme.protocol_id,
            seq_profile_type=enum.SeqProfileType.ALLELE,
            format=enum.SeqProfileFormat.ORDERED_ALLELE_IDS,
            locus_allele_id_map=locus_allele_id_map,
            locus_code_map_code=scheme.locus_code_map_code,
            content_hash=NULL_ID,
        )
    ]
    return sample


def _classification_sample(
    ref_data: SeqUploadRefData,
    classifier: Classifier,
    category_code: str,
    skip_if_category_unknown: bool,
) -> model.SampleForUpload:
    sample = create_sample_for_upload(ref_data)
    sample.seq_classifications = [
        model.SeqClassificationForUpload(  # type: ignore[call-arg]
            protocol_id=classifier.protocol_id,
            primary_category_code=category_code,
            skip_if_category_unknown=skip_if_category_unknown,
            format=enum.SeqClassificationFormat.PRIMARY_CATEGORY_ONLY,
            content_hash=NULL_ID,
            content="",
        )
    ]
    return sample


def _log_codes(result: model.UploadResult) -> set[str]:
    return {x.code for x in result.logs}


def _read_all[T](env: Env, crud_command: type[command.CrudCommand]) -> list[T]:
    return env.app.handle(  # type: ignore[no-any-return]
        crud_command(user=env.get_root_user(), operation=CrudOperation.READ_ALL)
    )


def test_allele_profile_by_locus_code_with_code_map_code_and_alleles_without_locus(
    env: Env, ref_data: SeqUploadRefData
) -> None:
    scheme = _create_locus_scheme(env)
    alleles = [_allele("ACGTACGTAA"), _allele("ACGTACGTCC"), _allele("ACGTACGTGG")]
    allele_ids = [x.id for x in alleles]
    assert all(x is not None for x in allele_ids)
    sample = _profile_sample(
        ref_data,
        scheme,
        {
            scheme.locus_codes[1]: allele_ids[1],  # type: ignore[dict-item]
            scheme.locus_codes[0]: allele_ids[0],  # type: ignore[dict-item]
            "NOT_IN_SET": allele_ids[2],  # type: ignore[dict-item]
        },
    )

    result = _upload(env, [sample], alleles)

    assert result.status == EtlStatus.CREATED
    profile_result = result.samples[0].seq_profiles[0]  # type: ignore[index]
    assert profile_result.status == EtlStatus.CREATED
    # The code outside the locus set is left out, with a warning
    assert "3fd9a6e2" in _log_codes(profile_result)
    profiles: list[model.SeqProfile] = _read_all(env, command.SeqProfileCrudCommand)
    stored_profile = next(x for x in profiles if x.id == profile_result.id)
    assert stored_profile.get_allele_ids() == allele_ids[:2]
    stored_alleles: list[model.Allele] = _read_all(env, command.AlleleCrudCommand)
    locus_by_allele_id = {x.id: x.locus_id for x in stored_alleles}
    assert locus_by_allele_id[allele_ids[0]] == scheme.locus_ids[0]
    assert locus_by_allele_id[allele_ids[1]] == scheme.locus_ids[1]
    # Its allele is referred to by no profile, so it is not stored
    assert allele_ids[2] not in locus_by_allele_id


def test_locus_code_map_gap_fails_the_sample_not_the_request(
    env: Env, ref_data: SeqUploadRefData
) -> None:
    scheme = _create_locus_scheme(env, map_all_loci=False)
    allele = _allele("ACGTACGTTT")
    assert allele.id is not None
    failing_sample = _profile_sample(
        ref_data, scheme, {scheme.locus_codes[0]: allele.id}
    )
    other_sample = create_sample_for_upload(ref_data)

    result = _upload(env, [failing_sample, other_sample], [allele])

    failing_result = result.samples[0]
    assert failing_result.status == EtlStatus.FAILED
    assert "8c41f0a9" in _log_codes(
        failing_result.seq_profiles[0]  # type: ignore[index]
    )
    assert result.samples[1].status == EtlStatus.CREATED


def test_classification_by_code_is_stored(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(
        ref_data, classifier, classifier.category_code, skip_if_category_unknown=True
    )

    result = _upload(env, [sample])

    assert result.status == EtlStatus.CREATED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert classification_result.status == EtlStatus.CREATED
    classifications: list[model.SeqClassification] = _read_all(
        env, command.SeqClassificationCrudCommand
    )
    stored = next(x for x in classifications if x.id == classification_result.id)
    assert stored.primary_category_id == classifier.category_id


def test_flagged_classification_with_unknown_code_is_skipped(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(
        ref_data, classifier, "UNKNOWN_SEROTYPE", skip_if_category_unknown=True
    )
    classifications_before = len(_read_all(env, command.SeqClassificationCrudCommand))

    result = _upload(env, [sample])

    assert result.samples[0].status == EtlStatus.CREATED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert classification_result.status == EtlStatus.SKIPPED
    assert "5b8e2d47" in _log_codes(classification_result)
    assert (
        len(_read_all(env, command.SeqClassificationCrudCommand))
        == classifications_before
    )


def test_unflagged_classification_with_unknown_code_fails_the_sample(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(
        ref_data, classifier, "UNKNOWN_SEROTYPE", skip_if_category_unknown=False
    )

    result = _upload(env, [sample])

    assert result.samples[0].status == EtlStatus.FAILED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert classification_result.status == EtlStatus.FAILED
    assert "ff4ff6db" in _log_codes(classification_result)


def test_flagged_unknown_category_keeps_the_failure_of_an_unknown_protocol(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    """A protocol failure still fails the sample when the flagged category is unknown.

    The other samples of the batch are uploaded.
    """
    failing = _classification_sample(
        ref_data, classifier, "UNKNOWN_SEROTYPE", skip_if_category_unknown=True
    )
    failing.seq_classifications = [
        x.model_copy(
            update={"protocol_id": NULL_ID, "protocol_code": f"UNKNOWN_{uuid4().hex}"}
        )
        for x in failing.seq_classifications or []
    ]
    # Without a classification: one without a seq on the same protocol may already be
    # stored by another test, and a DICT repository counts its NULL seq_id as equal.
    other = create_sample_for_upload(ref_data)

    result = _upload(env, [failing, other])

    assert result.samples[0].status == EtlStatus.FAILED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert classification_result.status == EtlStatus.FAILED
    assert classification_result.has_errors()
    assert "5b8e2d47" in _log_codes(classification_result)
    assert result.samples[1].status == EtlStatus.CREATED
