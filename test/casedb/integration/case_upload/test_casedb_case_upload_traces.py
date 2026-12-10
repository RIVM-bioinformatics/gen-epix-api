"""Integration test: the trace fields of a case upload in both directions.

Runs UploadCasesCommand against DICT and SQLite CASEDB apps, each with its local
SEQDB app, so the cases and samples are read back from real repositories.
"""

import copy
import logging
from dataclasses import dataclass
from test.casedb.casedb_test_client import CasedbTestClient as Env
from test.test_client.enum import EnumTestType
from test.test_client.pytest_params import BuildDbParams
from uuid import UUID, uuid4

import pytest

from gen_epix.casedb.domain import command, enum, model
from gen_epix.commondb.domain.enum import (
    AppType,
    DevRepositoryConfig,
    UploadAction,
)
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.commondb.domain.util import get_app_cfgs
from gen_epix.commondb.env import App
from gen_epix.etl.enum import EtlStatus
from gen_epix.fastapp import CrudOperation
from gen_epix.seqdb.domain import enum as seqdb_enum
from gen_epix.seqdb.domain import model as seqdb_model

TEST_TYPE = EnumTestType.CASEDB_INTEGRATION_CASE_UPLOAD_TRACES

SEQDB_APP_CFGS = get_app_cfgs(
    AppType.SEQDB,
    seqdb_enum.ServiceType,
    seqdb_enum.RepositoryType,
    TEST_TYPE,
)
CASEDB_APP_CFGS = get_app_cfgs(
    AppType.CASEDB,
    enum.ServiceType,
    enum.RepositoryType,
    TEST_TYPE,
    seqdb_app_cfgs=SEQDB_APP_CFGS,
)


@dataclass(frozen=True)
class RefData:
    """The reference data the tests upload cases against."""

    root_user: model.User
    case_type_id: UUID
    text_col_id: UUID
    read_set_col_id: UUID
    data_collection_id: UUID
    sequencing_protocol_id: UUID


_PARAMS = [
    BuildDbParams(True, DevRepositoryConfig.SA_SQLITE_EMPTY),
    BuildDbParams(True, DevRepositoryConfig.DICT_EMPTY),
]


@pytest.fixture(scope="module", name="env", params=_PARAMS, ids=[p.id for p in _PARAMS])
def get_test_client(request: pytest.FixtureRequest) -> Env:
    params: BuildDbParams = request.param
    cfg_key = f"{TEST_TYPE.value}__{params.dev_repository_config.value}"
    app_cfg = copy.copy(CASEDB_APP_CFGS[cfg_key])
    app_cfg._name = f"{TEST_TYPE.value}__{params.id}"
    app_cfg.cfg["service"]["seqdb"]["props"]["local_client"]["app_cfg"] = (
        SEQDB_APP_CFGS[cfg_key]
    )
    return Env.get_test_client(  # type: ignore[return-value]
        test_type=app_cfg.name,
        app_cfg=app_cfg,
        log_level=logging.ERROR,
        use_endpoints=not params.skip_endpoints,
    )


def _seqdb_app(env: Env) -> App:
    return env.app.impl.services[enum.ServiceType.SEQDB]._seqdb_app  # type: ignore[no-any-return]


@pytest.fixture(scope="module", name="ref_data")
def create_ref_data(env: Env) -> RefData:
    """Create a CaseType with a TEXT and a read set Col, and a SEQDB protocol."""
    root_user = env.get_root_user()
    env.set_obj(root_user)
    env.create_disease(root_user, "disease_1")
    env.create_etiological_agent(root_user, "etiological_agent_1")
    case_type = env.create_case_type(
        root_user, "case_type1", "disease_1", "etiological_agent_1"
    )
    env.create_ref_dim(root_user, "ref_dim1", enum.DimType.TEXT)
    env.create_ref_col(root_user, "ref_col1_1", enum.ColType.TEXT)
    env.create_ref_col(root_user, "ref_col1_2", enum.ColType.GENETIC_READS)
    env.create_dim(root_user, "dim1_1_1")
    text_col = env.create_col(root_user, "col1_1_1_1")
    read_set_col = env.create_col(root_user, "col1_1_1_2")
    data_collection = env.create_data_collection(root_user, "data_collection1")
    protocol = seqdb_model.Protocol(  # type: ignore[call-arg]
        id=uuid4(),
        code="sequencing_protocol1",
        name="sequencing_protocol1",
        protocol_type=seqdb_enum.ProtocolType.SEQUENCING,
    )
    seq_service = _seqdb_app(env).impl.services[seqdb_enum.ServiceType.SEQ]
    with seq_service.repository.uow() as uow:
        protocol = seq_service.repository.crud(
            uow, None, seqdb_model.Protocol, CrudOperation.CREATE_ONE, objs=protocol
        )
    assert case_type.id and text_col.id and read_set_col.id and data_collection.id
    assert protocol.id
    return RefData(
        root_user,
        case_type.id,
        text_col.id,
        read_set_col.id,
        data_collection.id,
        protocol.id,
    )


def _upload(
    env: Env,
    ref_data: RefData,
    case_for_upload: model.CaseForUpload,
    on_exists: UploadAction,
    on_new: UploadAction = UploadAction.CREATE,
) -> model.CaseBatchUploadResult:
    return env.handle(  # type: ignore[no-any-return]
        command.UploadCasesCommand(
            user=ref_data.root_user,
            case_type_id=ref_data.case_type_id,
            on_exists=on_exists.value,  # type: ignore[call-arg]
            on_new=on_new.value,  # type: ignore[call-arg]
            case_batch=model.CaseBatchForUpload(cases=[case_for_upload]),
        )
    )


def _read_case(env: Env, ref_data: RefData, case_id: UUID) -> model.Case:
    return env.app.handle(  # type: ignore[no-any-return]
        command.CaseCrudCommand(
            user=ref_data.root_user,
            operation=CrudOperation.READ_ONE,
            obj_ids=case_id,
        )
    )


def _read_sample(env: Env, sample_id: UUID) -> seqdb_model.Sample:
    seq_service = _seqdb_app(env).impl.services[seqdb_enum.ServiceType.SEQ]
    with seq_service.repository.uow() as uow:
        return seq_service.repository.crud(  # type: ignore[no-any-return]
            uow, None, seqdb_model.Sample, CrudOperation.READ_ONE, obj_ids=sample_id
        )


def _case(ref_data: RefData, case_id: UUID | None = None) -> model.Case:
    return model.Case(
        id=case_id,
        case_type_id=ref_data.case_type_id,
        created_in_data_collection_id=ref_data.data_collection_id,
        content={ref_data.text_col_id: f"value_{uuid4().hex[:8]}"},
    )


def _read_set(ref_data: RefData, sample_id: UUID) -> model.ReadSetForUpload:
    return model.ReadSetForUpload(  # type: ignore[call-arg]
        col_id=ref_data.read_set_col_id,
        sample_id=sample_id,
        protocol_id=ref_data.sequencing_protocol_id,
    )


class TestSkippedChildTraces:
    """A case whose new child is left out by on_new=SKIP still traces its sample."""

    def test_existing_case_and_sample_trace_each_other(
        self, env: Env, ref_data: RefData
    ) -> None:
        # A first case creates the sample
        sample_id = uuid4()
        first_result = _upload(
            env,
            ref_data,
            model.CaseForUpload(
                case=_case(ref_data), read_sets=[_read_set(ref_data, sample_id)]
            ),
            UploadAction.UPDATE,
        )
        first_case_id = first_result.cases[0].id
        assert first_case_id is not None
        # A second case exists, without a link to the sample yet
        case = _case(ref_data)
        create_result = _upload(
            env, ref_data, model.CaseForUpload(case=case), UploadAction.UPDATE
        )
        case_id = create_result.cases[0].id
        assert case_id is not None
        case.id = case_id

        batch_result = _upload(
            env,
            ref_data,
            model.CaseForUpload(case=case, read_sets=[_read_set(ref_data, sample_id)]),
            UploadAction.UPDATE,
            on_new=UploadAction.SKIP,
        )

        read_set_results = batch_result.cases[0].read_sets
        assert read_set_results is not None
        assert read_set_results[0].status == EtlStatus.SKIPPED
        assert read_set_results[0].id is None
        sample = _read_sample(env, sample_id)
        assert sample.casedb_case_trace == {
            first_case_id: ref_data.case_type_id,
            case_id: ref_data.case_type_id,
        }
        assert _read_case(env, ref_data, case_id).seqdb_sample_trace == {
            sample_id: NULL_ID
        }


class TestSkippedCaseTraces:
    """A case left out by on_exists=SKIP is traced from and to its new samples."""

    def test_skipped_case_and_its_new_sample_trace_each_other(
        self, env: Env, ref_data: RefData
    ) -> None:
        case = model.Case(
            case_type_id=ref_data.case_type_id,
            created_in_data_collection_id=ref_data.data_collection_id,
            content={ref_data.text_col_id: f"value_{uuid4().hex[:8]}"},
        )
        create_result = _upload(
            env, ref_data, model.CaseForUpload(case=case), UploadAction.UPDATE
        )
        case_id = create_result.cases[0].id
        assert case_id is not None
        stored_case = _read_case(env, ref_data, case_id)
        sample_id = uuid4()

        batch_result = _upload(
            env,
            ref_data,
            model.CaseForUpload(
                case=model.Case(
                    id=case_id,
                    case_type_id=ref_data.case_type_id,
                    created_in_data_collection_id=ref_data.data_collection_id,
                    content={ref_data.text_col_id: "changed, but skipped"},
                ),
                read_sets=[
                    model.ReadSetForUpload(  # type: ignore[call-arg]
                        col_id=ref_data.read_set_col_id,
                        sample_id=sample_id,
                        protocol_id=ref_data.sequencing_protocol_id,
                    )
                ],
            ),
            UploadAction.SKIP,
        )

        case_result = batch_result.cases[0]
        assert case_result.status == EtlStatus.SKIPPED
        assert case_result.read_sets is not None
        assert case_result.read_sets[0].status == EtlStatus.CREATED
        skipped_case = _read_case(env, ref_data, case_id)
        assert skipped_case.seqdb_sample_trace == {sample_id: NULL_ID}
        # Only the trace changed: the content of a skipped case stays as stored
        assert skipped_case.content == stored_case.content
        sample = _read_sample(env, sample_id)
        assert sample.casedb_case_trace == {case_id: ref_data.case_type_id}
