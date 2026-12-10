"""Integration test: trace fields of specimens and cohorts are only ever added to.

Covers the add-only merge of a person upload, the add-traces commands, and a
plain CRUD update of a cohort, which is how lsp-data stores recomputed cohorts.

Runs against DICT and SQLite, so the data must satisfy SQLite foreign keys.
The endpoints are not used because they do not work with SQLite (multi-threading).
"""

import copy
import logging
from datetime import date
from test.omopdb.integration.person_upload.ref_data import RefData
from test.omopdb.omopdb_test_client import OmopdbTestClient as Env
from test.test_client.enum import EnumTestType
from test.test_client.pytest_params import BuildDbParams
from uuid import UUID, uuid4

import pytest

from gen_epix.commondb.domain.enum import AppType, DevRepositoryConfig, UploadAction
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp.enum import CrudOperation
from gen_epix.omopdb.domain import command, enum, model

TEST_TYPE = EnumTestType.OMOPDB_INTEGRATION_TRACES

OMOPDB_APP_CFGS = get_app_cfgs(
    AppType.OMOPDB,
    enum.ServiceType,
    enum.RepositoryType,
    TEST_TYPE,
    log_any=False,
)

_PARAMS = [
    BuildDbParams(True, DevRepositoryConfig.SA_SQLITE_EMPTY),
    BuildDbParams(True, DevRepositoryConfig.DICT_EMPTY),
]


@pytest.fixture(scope="module", name="env", params=_PARAMS, ids=[p.id for p in _PARAMS])
def get_test_client(request: pytest.FixtureRequest) -> Env:
    params: BuildDbParams = request.param
    app_cfg = copy.copy(
        OMOPDB_APP_CFGS[f"{TEST_TYPE.value}__{params.dev_repository_config.value}"]
    )
    app_cfg._name = f"{TEST_TYPE.value}__{params.id}"
    return Env.get_test_client(  # type: ignore[return-value]
        test_type=app_cfg.name,
        app_cfg=app_cfg,
        log_level=logging.ERROR,
        use_endpoints=not params.skip_endpoints,
    )


def _upload_person_with_specimen(
    env: Env,
    ref_data: RefData,
    person_id: UUID,
    specimen_id: UUID,
    seqdb_sample_trace: dict[UUID, UUID],
    on_new: UploadAction = UploadAction.CREATE,
) -> model.PersonBatchUploadResult:
    person = model.PersonForUpload(  # type: ignore[call-arg]
        id=person_id,
        person=model.Person(
            year_of_birth=1990,
            gender_concept_id=ref_data.concept_id,
            race_concept_id=ref_data.concept_id,
            ethnicity_concept_id=ref_data.concept_id,
            person_type_concept_id=ref_data.concept_id,
        ),
        specimens=[
            model.SpecimenForUpload(  # type: ignore[call-arg]
                specimen_id=specimen_id,
                specimen_concept_id=ref_data.concept_id,
                specimen_type_concept_id=ref_data.concept_id,
                specimen_date=date(2026, 10, 1),
                seqdb_sample_trace=seqdb_sample_trace,
            )
        ],
    )
    return env.handle(  # type: ignore[no-any-return]
        command.UploadPersonsCommand(
            user=ref_data.root_user,
            person_batch=model.PersonBatchForUpload(persons=[person]),
            on_new=on_new,
            on_exists=UploadAction.UPDATE,
        )
    )


def _read_one(
    env: Env, ref_data: RefData, crud_command_class: type, obj_id: UUID
) -> model.Model:
    return env.app.handle(  # type: ignore[no-any-return]
        crud_command_class(
            user=ref_data.root_user,
            operation=CrudOperation.READ_ONE,
            obj_ids=obj_id,
        )
    )


def _create_cohort(env: Env, ref_data: RefData, person_id: UUID) -> model.Cohort:
    cohort_definition: model.CohortDefinition = env.app.handle(
        command.CohortDefinitionCrudCommand(
            user=ref_data.root_user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.CohortDefinition(
                cohort_definition_name=f"traces_{uuid4().hex[:8]}",
                definition_type_concept_id=ref_data.concept_id,
                subject_concept_id=ref_data.concept_id,
            ),
        )
    )
    assert cohort_definition.cohort_definition_id is not None
    return env.app.handle(  # type: ignore[no-any-return]
        command.CohortCrudCommand(
            user=ref_data.root_user,
            operation=CrudOperation.CREATE_ONE,
            objs=model.Cohort(
                cohort_definition_id=cohort_definition.cohort_definition_id,
                subject_id=person_id,
                cohort_start_date=date(2026, 10, 1),
                cohort_end_date=date(2026, 10, 15),
            ),
        )
    )


class TestSpecimenTraces:
    """Specimen.seqdb_sample_trace keeps every entry, with NULL_ID as the scope."""

    def test_upload_stores_and_merges_entries_without_scope(
        self, env: Env, ref_data: RefData
    ) -> None:
        person_id, specimen_id = uuid4(), uuid4()
        sample_id1, sample_id2 = uuid4(), uuid4()

        created = _upload_person_with_specimen(
            env, ref_data, person_id, specimen_id, {sample_id1: NULL_ID}
        )
        updated = _upload_person_with_specimen(
            env, ref_data, person_id, specimen_id, {sample_id2: NULL_ID}
        )
        unchanged = _upload_person_with_specimen(
            env, ref_data, person_id, specimen_id, {}
        )

        assert not created.has_errors()
        assert not updated.has_errors()
        assert not unchanged.has_errors()
        specimen = _read_one(env, ref_data, command.SpecimenCrudCommand, specimen_id)
        assert isinstance(specimen, model.Specimen)
        assert specimen.seqdb_sample_trace == {sample_id1: NULL_ID, sample_id2: NULL_ID}

    def test_add_specimen_traces_adds_and_reports_per_id(
        self, env: Env, ref_data: RefData
    ) -> None:
        person_id, specimen_id = uuid4(), uuid4()
        sample_id1, sample_id2, missing_id = uuid4(), uuid4(), uuid4()
        _upload_person_with_specimen(
            env, ref_data, person_id, specimen_id, {sample_id1: NULL_ID}
        )

        first = env.app.handle(
            command.AddSpecimenTracesCommand(
                user=ref_data.root_user,
                traces={
                    specimen_id: {"seqdb_sample_trace": {sample_id2: NULL_ID}},
                    missing_id: {"seqdb_sample_trace": {sample_id2: NULL_ID}},
                },
            )
        )
        second = env.app.handle(
            command.AddSpecimenTracesCommand(
                user=ref_data.root_user,
                traces={specimen_id: {"seqdb_sample_trace": {sample_id2: NULL_ID}}},
            )
        )

        assert first == model.TraceUpdateResult(
            updated_ids=[specimen_id], missing_ids=[missing_id]
        )
        assert second == model.TraceUpdateResult(unchanged_ids=[specimen_id])
        specimen = _read_one(env, ref_data, command.SpecimenCrudCommand, specimen_id)
        assert isinstance(specimen, model.Specimen)
        assert specimen.seqdb_sample_trace == {sample_id1: NULL_ID, sample_id2: NULL_ID}
        assert specimen.specimen_date == date(2026, 10, 1)

    def test_add_traces_rejects_other_fields(self, ref_data: RefData) -> None:
        with pytest.raises(ValueError, match="Not trace fields of Specimen"):
            command.AddSpecimenTracesCommand(
                user=ref_data.root_user,
                traces={uuid4(): {"specimen_date": {uuid4(): NULL_ID}}},
            )

    def test_add_traces_rejects_a_none_scope(self, ref_data: RefData) -> None:
        """None would delete the entry in the sub field dict merge, so it is refused."""
        with pytest.raises(ValueError, match="seqdb_sample_trace"):
            command.AddSpecimenTracesCommand(
                user=ref_data.root_user,
                traces={uuid4(): {"seqdb_sample_trace": {uuid4(): None}}},  # type: ignore[dict-item]
            )

    def test_crud_update_without_trace_keeps_trace(
        self, env: Env, ref_data: RefData
    ) -> None:
        person_id, specimen_id, sample_id = uuid4(), uuid4(), uuid4()
        _upload_person_with_specimen(
            env, ref_data, person_id, specimen_id, {sample_id: NULL_ID}
        )
        specimen = _read_one(env, ref_data, command.SpecimenCrudCommand, specimen_id)
        assert isinstance(specimen, model.Specimen)
        updated = specimen.model_copy(
            update={"specimen_date": date(2026, 10, 2), "seqdb_sample_trace": {}}
        )

        env.app.handle(
            command.SpecimenCrudCommand(
                user=ref_data.root_user,
                operation=CrudOperation.UPDATE_ONE,
                objs=updated,
            )
        )

        stored = _read_one(env, ref_data, command.SpecimenCrudCommand, specimen_id)
        assert isinstance(stored, model.Specimen)
        assert stored.specimen_date == date(2026, 10, 2)
        assert stored.seqdb_sample_trace == {sample_id: NULL_ID}


class TestCohortTraces:
    """Cohort.casedb_case_trace is added to by command and kept by CRUD updates."""

    def test_add_cohort_traces(self, env: Env, ref_data: RefData) -> None:
        person_id = uuid4()
        _upload_person_with_specimen(env, ref_data, person_id, uuid4(), {})
        cohort = _create_cohort(env, ref_data, person_id)
        assert cohort.cohort_id is not None
        case_id, case_type_id = uuid4(), uuid4()

        result = env.app.handle(
            command.AddCohortTracesCommand(
                user=ref_data.root_user,
                traces={
                    cohort.cohort_id: {"casedb_case_trace": {case_id: case_type_id}}
                },
            )
        )

        assert result == model.TraceUpdateResult(updated_ids=[cohort.cohort_id])
        stored = _read_one(env, ref_data, command.CohortCrudCommand, cohort.cohort_id)
        assert isinstance(stored, model.Cohort)
        assert stored.casedb_case_trace == {case_id: case_type_id}

    def test_crud_update_without_trace_keeps_trace(
        self, env: Env, ref_data: RefData
    ) -> None:
        """A recomputed cohort is stored without its trace; the trace must survive."""
        person_id = uuid4()
        _upload_person_with_specimen(env, ref_data, person_id, uuid4(), {})
        cohort = _create_cohort(env, ref_data, person_id)
        assert cohort.cohort_id is not None
        case_id, case_type_id = uuid4(), uuid4()
        env.app.handle(
            command.AddCohortTracesCommand(
                user=ref_data.root_user,
                traces={
                    cohort.cohort_id: {"casedb_case_trace": {case_id: case_type_id}}
                },
            )
        )
        recomputed = cohort.model_copy(
            update={"cohort_end_date": date(2026, 10, 30), "casedb_case_trace": {}}
        )

        env.app.handle(
            command.CohortCrudCommand(
                user=ref_data.root_user,
                operation=CrudOperation.UPDATE_ONE,
                objs=recomputed,
            )
        )

        stored = _read_one(env, ref_data, command.CohortCrudCommand, cohort.cohort_id)
        assert isinstance(stored, model.Cohort)
        assert stored.cohort_end_date == date(2026, 10, 30)
        assert stored.casedb_case_trace == {case_id: case_type_id}


def test_statuses_are_reported(env: Env, ref_data: RefData) -> None:
    """Sanity check that a person with a traced specimen is created."""
    result = _upload_person_with_specimen(
        env, ref_data, uuid4(), uuid4(), {uuid4(): NULL_ID}
    )
    assert result.persons[0].status == EtlStatus.CREATED
