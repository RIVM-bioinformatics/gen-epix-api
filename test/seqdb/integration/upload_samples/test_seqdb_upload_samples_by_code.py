"""Integration test: a sample upload refers to loci and categories by code.

Runs UploadSamplesCommand against empty DICT and SQLite SEQDB apps, directly and over
HTTP. An allele profile is keyed by locus code, with its locus code map given by code
and its alleles without a locus: SEQDB resolves both. A classification gives its
category by code. The batch may carry new categories, which the upload creates; an
unknown code without a batch category fails the classification and its sample.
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
    category_name: str
    category_set_id: UUID
    category_set_code: str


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


@pytest.fixture
def classifier(env: Env, ref_data: SeqUploadRefData) -> Classifier:
    """A new classification protocol and one category of its set, per test.

    A DICT repository counts two classifications without a seq on the same protocol as
    duplicates, so each test that stores one gets its own protocol. Depends on
    ref_data, which registers the root user with the test client.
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
    category_set: model.SeqCategorySet = env.app.handle(
        command.SeqCategorySetCrudCommand(
            user=user,
            operation=CrudOperation.READ_ONE,
            obj_ids=protocol.seq_category_set_id,
        )
    )
    return Classifier(
        protocol.id,
        category.id,
        category_code,
        category.name,
        protocol.seq_category_set_id,
        category_set.code,
    )


def _upload(
    env: Env,
    samples: list[model.SampleForUpload],
    alleles: list[model.AlleleForUpload] | None = None,
    seq_categories: list[model.SeqCategoryForUpload] | None = None,
) -> model.SampleBatchUploadResult:
    # As lsp-data uploads: a failed sample does not stop the others
    return env.handle(  # type: ignore[no-any-return]
        command.UploadSamplesCommand(
            user=env.get_root_user(),
            sample_batch=model.SampleBatchForUpload(
                samples=samples, alleles=alleles or [], seq_categories=seq_categories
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
    category_code: str,
    protocol_id: UUID,
) -> model.SampleForUpload:
    sample = create_sample_for_upload(ref_data)
    sample.seq_classifications = [
        model.SeqClassificationForUpload(  # type: ignore[call-arg]
            protocol_id=protocol_id,
            primary_category_code=category_code,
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


def _new_code() -> str:
    return f"NEW_{uuid4().hex.upper()}"


def _read_category(env: Env, category_id: UUID) -> model.SeqCategory | None:
    categories: list[model.SeqCategory] = _read_all(env, command.SeqCategoryCrudCommand)
    return next((x for x in categories if x.id == category_id), None)


def test_classification_by_code_is_stored(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(
        ref_data, classifier.category_code, classifier.protocol_id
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


def test_new_batch_category_is_created_with_a_warning(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    code = _new_code()
    sample = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code,
        name=code.title(),
        seq_category_set_code=classifier.category_set_code,
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.samples[0].status == EtlStatus.CREATED
    assert "391d12ff" in _log_codes(result)
    category_id = model.SeqCategory.derive_id(classifier.category_set_code, code)
    stored_category = _read_category(env, category_id)
    assert stored_category is not None
    assert (stored_category.code, stored_category.name) == (code, code.title())
    assert stored_category.seq_category_set_id == classifier.category_set_id
    classifications: list[model.SeqClassification] = _read_all(
        env, command.SeqClassificationCrudCommand
    )
    classification_id = result.samples[0].seq_classifications[0].id  # type: ignore[index]
    stored = next(x for x in classifications if x.id == classification_id)
    assert stored.primary_category_id == category_id


def test_stored_category_wins_over_a_batch_category_with_another_name(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(
        ref_data, classifier.category_code, classifier.protocol_id
    )
    seq_category = model.SeqCategoryForUpload(
        code=classifier.category_code,
        name=f"Other name {uuid4().hex}",
        seq_category_set_id=classifier.category_set_id,
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.samples[0].status == EtlStatus.CREATED
    assert "2b9d4c61" in _log_codes(result)
    assert "391d12ff" not in _log_codes(result)
    stored_category = _read_category(env, classifier.category_id)
    assert stored_category is not None
    assert stored_category.name == classifier.category_name
    classifications: list[model.SeqClassification] = _read_all(
        env, command.SeqClassificationCrudCommand
    )
    classification_id = result.samples[0].seq_classifications[0].id  # type: ignore[index]
    stored = next(x for x in classifications if x.id == classification_id)
    assert stored.primary_category_id == classifier.category_id


def test_unknown_code_without_batch_category_fails_the_sample(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    sample = _classification_sample(ref_data, _new_code(), classifier.protocol_id)

    result = _upload(env, [sample])

    assert result.samples[0].status == EtlStatus.FAILED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert classification_result.status == EtlStatus.FAILED
    assert "ff4ff6db" in _log_codes(classification_result)


def test_new_batch_category_outside_the_protocol_set_fails_the_sample(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    """A new category in a set other than its classification protocol's fails the sample.

    The other samples of the batch are uploaded.
    """
    other_protocol = env.create_seq_classification_protocol(
        env.get_root_user(), f"classification_{uuid4().hex}"
    )
    assert other_protocol.seq_category_set_id is not None
    code = _new_code()
    failing = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code,
        name=code.title(),
        seq_category_set_id=other_protocol.seq_category_set_id,
    )
    other = create_sample_for_upload(ref_data)

    result = _upload(env, [failing, other], seq_categories=[seq_category])

    assert result.samples[0].status == EtlStatus.FAILED
    classification_result = result.samples[0].seq_classifications[0]  # type: ignore[index]
    assert "71a4a25a" in _log_codes(classification_result)
    assert result.samples[1].status == EtlStatus.CREATED


def test_batch_category_with_unknown_set_code_fails_the_batch(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    code = _new_code()
    sample = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code, name=code.title(), seq_category_set_code=f"UNKNOWN_{uuid4().hex}"
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.status == EtlStatus.FAILED
    assert "7e3f0b58" in _log_codes(result)
    assert (
        _read_category(
            env, model.SeqCategory.derive_id(classifier.category_set_code, code)
        )
        is None
    )


def test_batch_category_given_by_set_id_gets_the_id_of_its_set_code(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    code = _new_code()
    sample = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code,
        name=code.title(),
        seq_category_set_id=classifier.category_set_id,
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.samples[0].status == EtlStatus.CREATED
    stored_category = _read_category(
        env, model.SeqCategory.derive_id(classifier.category_set_code, code)
    )
    assert stored_category is not None
    assert stored_category.code == code


def test_batch_category_with_unknown_set_id_fails_the_batch(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    code = _new_code()
    sample = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code, name=code.title(), seq_category_set_id=uuid4()
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.status == EtlStatus.FAILED
    assert "7e3f0b58" in _log_codes(result)


def test_batch_category_with_a_stored_name_under_another_code_fails_the_batch(
    env: Env, ref_data: SeqUploadRefData, classifier: Classifier
) -> None:
    code = _new_code()
    sample = _classification_sample(ref_data, code, classifier.protocol_id)
    seq_category = model.SeqCategoryForUpload(
        code=code,
        name=classifier.category_name,
        seq_category_set_id=classifier.category_set_id,
    )

    result = _upload(env, [sample], seq_categories=[seq_category])

    assert result.status == EtlStatus.FAILED
    assert "5c1e7a92" in _log_codes(result)
