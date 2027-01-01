"""Expose seqdb api.seq API adapters and request representations."""

# Same-name import aliases are kept explicit as a repository convention.
# ruff: noqa: PLC0414

from collections.abc import Iterable
from datetime import datetime
from functools import partial
from typing import Any
from uuid import UUID

from fastapi import APIRouter, FastAPI
from fastapi.responses import StreamingResponse

from gen_epix.commondb.api import AddTracesRequestBody
from gen_epix.commondb.api.exc import ExceptionHandler, handle_command
from gen_epix.commondb.app_impl_details import AppImplDetails
from gen_epix.fastapp import App
from gen_epix.fastapp.api import CrudEndpointGenerator

# The request and response models stay importable from this module
# pylint: disable=useless-import-alias, unused-import
from gen_epix.seqdb.api.model import (
    CalculatePhylogeneticTreeRequestBody as CalculatePhylogeneticTreeRequestBody,
)
from gen_epix.seqdb.api.model import (
    ConvertSeqFormatRequestBody as ConvertSeqFormatRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveBestSeqClassificationPerSampleRequestBody as RetrieveBestSeqClassificationPerSampleRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveBestSeqPerSampleRequestBody as RetrieveBestSeqPerSampleRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveBestSeqProfilePerSampleRequestBody as RetrieveBestSeqProfilePerSampleRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveSampleIdentifiersByIdsRequestBody as RetrieveSampleIdentifiersByIdsRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveSamplesByIdsRequestBody as RetrieveSamplesByIdsRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveSeqDistancesBySeqProfilesRequestBody as RetrieveSeqDistancesBySeqProfilesRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveSeqFastaRequestBody as RetrieveSeqFastaRequestBody,
)
from gen_epix.seqdb.api.model import (
    RetrieveSimilarProfilesRequestBody as RetrieveSimilarProfilesRequestBody,
)
from gen_epix.seqdb.api.model import (
    UpdateSeqDistancesRequestBody as UpdateSeqDistancesRequestBody,
)
from gen_epix.seqdb.api.model import (
    UploadSamplesRequestBody as UploadSamplesRequestBody,
)
from gen_epix.seqdb.domain import command, enum, model


def create_seq_endpoints(
    router: APIRouter | FastAPI,
    app: App,
    handle_exception: ExceptionHandler | None = None,
    **kwargs: Any,
) -> None:
    """Register all non-CRUD seqdb endpoints on the given router."""
    assert handle_exception
    app_impl: AppImplDetails = app.impl
    registered_user_dependency = app_impl.registered_user_dependency

    @router.post(
        "/calculate/phylogenetic_tree",
        operation_id="retrieve__phylogenetic_tree",
        name="RetrievePhylogeneticTree",
        description=command.CalculatePhylogeneticTreeCommand.__doc__,
    )
    def retrieve__phylogenetic_tree(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: CalculatePhylogeneticTreeRequestBody,
    ) -> model.PhylogeneticTree:
        """See router description."""
        retval: model.PhylogeneticTree = handle_command(
            app=app,
            user=user,
            exception_code="dc71bce0",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.seq_profile_ids
            ),
            input_command=command.CalculatePhylogeneticTreeCommand(
                user=user,
                protocol_id=request_body.protocol_id,
                tree_algorithm=request_body.tree_algorithm,
                seq_profile_ids=request_body.seq_profile_ids,
                leaf_names=request_body.leaf_names,
                allowed_qc_results=request_body.allowed_qc_results,
            ),
        )
        return retval

    @router.post(
        "/retrieve/similar_profiles",
        operation_id="retrieve__similar_profiles",
        name="RetrieveSimilarProfiles",
        description=command.RetrieveSimilarProfilesCommand.__doc__,
    )
    def retrieve__similar_profiles(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveSimilarProfilesRequestBody,
    ) -> list[UUID]:
        """See router description."""
        retval: list[UUID] = handle_command(
            app=app,
            user=user,
            exception_code="b1c8e5d9",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.profile_ids
            ),
            input_command=command.RetrieveSimilarProfilesCommand(
                user=user,
                protocol_id=request_body.protocol_id,
                profile_ids=request_body.profile_ids,
                max_distance=request_body.max_distance,
            ),
        )
        return retval

    @router.post(
        "/retrieve/sample_ids_by_query",
        operation_id="retrieve__sample_ids_by_query",
        name="RetrieveSampleIDsByQuery",
        description=command.RetrieveSamplesByQueryCommand.__doc__,
    )
    def retrieve__sample_ids_by_query(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: model.SampleQuery,
    ) -> model.SampleQueryResult:
        """See router description."""
        retval: model.SampleQueryResult = handle_command(
            app=app,
            user=user,
            exception_code="8f3a1c7d",
            input_handle_exception=handle_exception,
            input_command=command.RetrieveSamplesByQueryCommand(
                user=user,
                sample_query=request_body,
            ),
        )
        return retval

    @router.post(
        "/retrieve/samples_by_ids",
        operation_id="retrieve__samples_by_ids",
        name="RetrieveSamplesByIDs",
        description=command.RetrieveSamplesByIdCommand.__doc__,
    )
    def retrieve__samples_by_ids(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveSamplesByIdsRequestBody,
    ) -> list[model.FullSample]:
        """See router description."""
        retval: list[model.FullSample] = handle_command(
            app=app,
            user=user,
            exception_code="ac218f73",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.sample_ids
            ),
            input_command=command.RetrieveSamplesByIdCommand(
                user=user,
                sample_ids=request_body.sample_ids,
            ),
        )
        return retval

    @router.post(
        "/retrieve/sample_identifiers_by_ids",
        operation_id="retrieve__sample_identifiers_by_ids",
        name="RetrieveSampleIdentifiersByIDs",
        description=command.RetrieveSampleIdentifiersByIdCommand.__doc__,
    )
    def retrieve__sample_identifiers_by_ids(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveSampleIdentifiersByIdsRequestBody,
    ) -> list[model.SampleIdentifier]:
        """See router description."""
        retval: list[model.SampleIdentifier] = handle_command(
            app=app,
            user=user,
            exception_code="b3f91a2e",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.sample_ids
            ),
            input_command=command.RetrieveSampleIdentifiersByIdCommand(
                user=user,
                sample_ids=request_body.sample_ids,
            ),
        )
        return retval

    @router.post(
        "/retrieve/seq_distances_by_seq_profiles",
        operation_id="retrieve__seq_distances_by_seq_profiles",
        name="RetrieveSeqDistancesBySeqProfiles",
        description=command.RetrieveSeqDistancesBySeqProfilesCommand.__doc__,
    )
    def retrieve__seq_distances_by_seq_profiles(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveSeqDistancesBySeqProfilesRequestBody,
    ) -> list[model.FilteredSeqDistance]:
        """See router description."""
        try:
            retrieve_command = command.RetrieveSeqDistancesBySeqProfilesCommand(
                user=user,
                filter_other_seq_profiles=request_body.filter_other_seq_profiles,
                seq_profile_ids=request_body.seq_profile_ids,
                protocol_id=request_body.protocol_id,
                allowed_qc_results=request_body.allowed_qc_results,
            )
        except Exception as exception:
            handle_exception(
                "f1c2d3e4", user, exception, request_ids=request_body.seq_profile_ids
            )
            raise

        retval: list[model.FilteredSeqDistance] = handle_command(
            app=app,
            user=user,
            exception_code="f1c2d3e4",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.seq_profile_ids
            ),
            input_command=retrieve_command,
        )
        return retval

    @router.post(
        "/retrieve/seq_fasta",
        operation_id="retrieve__seq_fasta",
        name="RetrieveSeqFasta",
        description=command.RetrieveSeqFastaCommand.__doc__,
    )
    def retrieve__seq_fasta(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveSeqFastaRequestBody,
    ) -> StreamingResponse:
        """See router description."""
        fasta_iterable: Iterable[str] = handle_command(
            app=app,
            user=user,
            exception_code="e4f3b8c1",
            input_handle_exception=handle_exception,
            input_command=command.RetrieveSeqFastaCommand(
                user=user,
                seq_ids=request_body.seq_ids,
                wrap=request_body.wrap,
            ),
        )

        return StreamingResponse(
            fasta_iterable,
            media_type="application/x-fasta",
            headers={
                "Content-Disposition": f'attachment; filename="{request_body.file_name}"'
            },
        )

    @router.post(
        "/convert/seq_format",
        operation_id="convert__seq_format",
        name="ConvertSeqFormat",
        description=command.ConvertSeqFormatCommand.__doc__,
    )
    def convert__seq_format(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: ConvertSeqFormatRequestBody,
    ) -> list[UUID]:
        """See router description."""
        retval: list[UUID] = handle_command(
            app=app,
            user=user,
            exception_code="b8c4d2e1",
            input_handle_exception=partial(
                handle_exception, request_ids=request_body.seq_ids
            ),
            input_command=command.ConvertSeqFormatCommand(
                user=user,
                seq_ids=request_body.seq_ids,
                from_format=request_body.from_format,
                to_format=request_body.to_format,
                to_ref_seq_id=request_body.to_ref_seq_id,
            ),
        )
        return retval

    @router.post(
        "/retrieve/seq_distance_last_modified/{protocol_id}",
        operation_id="retrieve__seq_distance_last_modified",
        name="RetrieveSeqDistanceLastModified",
        description=command.RetrieveSeqDistanceLastModifiedCommand.__doc__,
    )
    def retrieve__seq_distance_last_modified(
        user: registered_user_dependency,  # type: ignore[valid-type]
        protocol_id: UUID,
    ) -> datetime | None:
        """See router description."""
        retval: datetime | None = handle_command(
            app=app,
            user=user,
            exception_code="d9e5f4a7",
            input_handle_exception=handle_exception,
            input_command=command.RetrieveSeqDistanceLastModifiedCommand(
                user=user,
                protocol_id=protocol_id,
            ),
        )
        return retval

    @router.post(
        "/update/seq_distances",
        operation_id="update__seq_distances",
        name="UpdateSeqDistances",
        description=command.UpdateSeqDistancesCommand.__doc__,
    )
    def update__seq_distances(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: UpdateSeqDistancesRequestBody,
    ) -> list[model.CalculateSeqDistancesEtlResult]:
        """See router description."""
        retval: list[model.CalculateSeqDistancesEtlResult] = handle_command(
            app=app,
            user=user,
            exception_code="a7b3c1d2",
            input_handle_exception=handle_exception,
            input_command=command.UpdateSeqDistancesCommand(
                user=user,
                protocol_id=request_body.protocol_id,
                limit=request_body.limit,
                existing_chunk_size=request_body.existing_chunk_size,
                use_numpy_allele_distance=request_body.use_numpy_allele_distance,
            ),
        )
        return retval

    @router.post(
        "/upload/samples",
        operation_id="upload__samples",
        name="UploadSamples",
        description=command.UploadSamplesCommand.__doc__,
    )
    def upload__samples(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: UploadSamplesRequestBody,
    ) -> model.SampleBatchUploadResult:
        """See router description."""
        retval: model.SampleBatchUploadResult = handle_command(
            app=app,
            user=user,
            exception_code="f1d282b4",
            input_handle_exception=handle_exception,
            input_command=command.UploadSamplesCommand(
                user=user,
                **request_body.model_dump(exclude={"user"}),
            ),
        )
        return retval

    @router.post(
        "/add/sample_traces",
        operation_id="add__sample_traces",
        name="AddSampleTraces",
        description=command.AddSampleTracesCommand.__doc__,
    )
    async def add__sample_traces(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: AddTracesRequestBody,
    ) -> model.TraceUpdateResult:
        """See router description."""
        retval: model.TraceUpdateResult = handle_command(
            app=app,
            user=user,
            exception_code="6e0f93b7",
            input_handle_exception=handle_exception,
            input_command=command.AddSampleTracesCommand(
                user=user, traces=request_body.traces
            ),
        )
        return retval

    # CRUD
    crud_endpoint_sets = CrudEndpointGenerator.create_crud_endpoint_set_for_domain(
        app,
        service_type=enum.ServiceType.SEQ,
        user_dependency=registered_user_dependency,
    )
    CrudEndpointGenerator.generate_endpoints(
        router, crud_endpoint_sets, handle_exception
    )

    @router.post(
        "/retrieve/best_seq_per_sample",
        operation_id="retrieve__best_seq_per_sample",
        name="RetrieveBestSeqPerSample",
        description=command.RetrieveBestSeqPerSampleCommand.__doc__,
    )
    def retrieve__best_seq_per_sample(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveBestSeqPerSampleRequestBody,
    ) -> dict[UUID, UUID]:
        """See router description."""
        retval: dict[UUID, UUID] = handle_command(
            app=app,
            user=user,
            exception_code="c3f7a9e1",
            input_handle_exception=(
                partial(handle_exception, request_ids=request_body.sample_ids)
                if request_body.sample_ids is not None
                else handle_exception
            ),
            input_command=command.RetrieveBestSeqPerSampleCommand(
                user=user,
                protocol_ids=request_body.protocol_ids,
                sample_ids=request_body.sample_ids,
            ),
        )
        return retval

    @router.post(
        "/retrieve/best_seq_profile_per_sample",
        operation_id="retrieve__best_seq_profile_per_sample",
        name="RetrieveBestSeqProfilePerSample",
        description=command.RetrieveBestSeqProfilePerSampleCommand.__doc__,
    )
    def retrieve__best_seq_profile_per_sample(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveBestSeqProfilePerSampleRequestBody,
    ) -> dict[UUID, UUID]:
        """See router description."""
        retval: dict[UUID, UUID] = handle_command(
            app=app,
            user=user,
            exception_code="e2b4d8f6",
            input_handle_exception=(
                partial(handle_exception, request_ids=request_body.sample_ids)
                if request_body.sample_ids is not None
                else handle_exception
            ),
            input_command=command.RetrieveBestSeqProfilePerSampleCommand(
                user=user,
                protocol_ids=request_body.protocol_ids,
                sample_ids=request_body.sample_ids,
            ),
        )
        return retval

    @router.post(
        "/retrieve/best_seq_classification_per_sample",
        operation_id="retrieve__best_seq_classification_per_sample",
        name="RetrieveBestSeqClassificationPerSample",
        description=command.RetrieveBestSeqClassificationPerSampleCommand.__doc__,
    )
    def retrieve__best_seq_classification_per_sample(
        user: registered_user_dependency,  # type: ignore[valid-type]
        request_body: RetrieveBestSeqClassificationPerSampleRequestBody,
    ) -> dict[UUID, UUID]:
        """See router description."""
        retval: dict[UUID, UUID] = handle_command(
            app=app,
            user=user,
            exception_code="a6f1c3d9",
            input_handle_exception=(
                partial(handle_exception, request_ids=request_body.sample_ids)
                if request_body.sample_ids is not None
                else handle_exception
            ),
            input_command=command.RetrieveBestSeqClassificationPerSampleCommand(
                user=user,
                protocol_ids=request_body.protocol_ids,
                sample_ids=request_body.sample_ids,
                ranking_strategy=request_body.ranking_strategy,
                return_primary_category_id=request_body.return_primary_category_id,
            ),
        )
        return retval
