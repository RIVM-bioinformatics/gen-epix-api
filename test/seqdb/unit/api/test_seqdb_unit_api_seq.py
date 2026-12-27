"""Verify command dispatch and exception forwarding for sequence API adapters."""

from typing import Annotated, Any
from uuid import UUID, uuid4

import pytest
from fastapi import APIRouter, Depends
from fastapi.routing import APIRoute
from pydantic import ValidationError

from gen_epix.seqdb.api.seq import (
    RetrieveBestSeqPerSampleRequestBody,
    RetrieveSeqDistancesBySeqProfilesRequestBody,
    RetrieveSeqFastaRequestBody,
    UpdateSeqDistancesRequestBody,
    create_seq_endpoints,
)
from test.util.mock_compat import Mock


@pytest.fixture(name="seq_api")
def fixture_seq_api() -> tuple[Mock, Mock, dict[str, APIRoute]]:
    """Register sequence routes with a mock dispatcher and exception handler."""
    router = APIRouter()
    app = Mock()
    app.impl.registered_user_dependency = Annotated[Any, Depends(lambda: None)]
    app.domain.get_dag_sorted_entities.return_value = []
    handle_exception = Mock()
    create_seq_endpoints(router, app, handle_exception)
    routes = {
        route.name: route for route in router.routes if isinstance(route, APIRoute)
    }
    return app, handle_exception, routes


def test_retrieve_best_seq_returns_app_result(
    seq_api: tuple[Mock, Mock, dict[str, APIRoute]],
) -> None:
    """Return the dispatched command result unchanged."""
    app, handle_exception, routes = seq_api
    sample_id = uuid4()
    app.handle.return_value = {sample_id: uuid4()}
    request = RetrieveBestSeqPerSampleRequestBody(sample_ids={sample_id})

    result = routes["RetrieveBestSeqPerSample"].endpoint(None, request)

    assert result is app.handle.return_value
    handle_exception.assert_not_called()


@pytest.mark.parametrize(
    ("max_new_profiles", "limit", "expected_limit"),
    [
        (10, None, 10),
        (10, 3, 3),
    ],
)
def test_update_distances_request_normalizes_deprecated_limit(
    max_new_profiles: int, limit: int | None, expected_limit: int
) -> None:
    """Use the deprecated value only when the current limit is absent."""
    request = UpdateSeqDistancesRequestBody(
        protocol_id=UUID("00000000-0000-0000-0000-000000000001"),
        max_new_profiles=max_new_profiles,
        limit=limit,
    )

    assert request.limit == expected_limit


def test_retrieve_seq_fasta_request_defaults_wrap() -> None:
    """Use the sequence command's default wrapping width for API requests."""
    request = RetrieveSeqFastaRequestBody(
        seq_ids=[uuid4()], file_name="sequences.fasta"
    )

    assert request.wrap == 80


def test_retrieve_seq_fasta_route_forwards_wrap(
    seq_api: tuple[Mock, Mock, dict[str, APIRoute]],
) -> None:
    """Forward the request's wrapping width in the dispatched command."""
    app, _, routes = seq_api
    app.handle.return_value = iter([">sequence\nacgt\n"])
    request = RetrieveSeqFastaRequestBody(
        seq_ids=[uuid4()], wrap=0, file_name="sequences.fasta"
    )

    routes["RetrieveSeqFasta"].endpoint(None, request)

    command = app.handle.call_args.args[0]
    assert command.wrap == 0


def test_retrieve_seq_distances_forwards_result_and_profile_ids(
    seq_api: tuple[Mock, Mock, dict[str, APIRoute]],
) -> None:
    """Dispatch a distance query and return its result."""
    app, handle_exception, routes = seq_api
    app.handle.return_value = ["distance"]
    profile_ids = [uuid4(), uuid4()]
    request = RetrieveSeqDistancesBySeqProfilesRequestBody(
        seq_profile_ids=profile_ids,
        protocol_id=uuid4(),
    )

    result = routes["RetrieveSeqDistancesBySeqProfiles"].endpoint(None, request)

    assert result == ["distance"]
    dispatched_command = app.handle.call_args.args[0]
    assert dispatched_command.seq_profile_ids == profile_ids
    handle_exception.assert_not_called()


def test_retrieve_seq_distances_forwards_invalid_command_ids(
    seq_api: tuple[Mock, Mock, dict[str, APIRoute]],
) -> None:
    """Translate command validation errors with the requested profile IDs."""
    _, handle_exception, routes = seq_api
    dispatch_error = LookupError("handled")
    handle_exception.side_effect = dispatch_error
    profile_id = uuid4()
    request = RetrieveSeqDistancesBySeqProfilesRequestBody(
        seq_profile_ids=[profile_id, profile_id],
        protocol_id=uuid4(),
    )

    with pytest.raises(LookupError, match="handled"):
        routes["RetrieveSeqDistancesBySeqProfiles"].endpoint(None, request)

    code, user, validation_error = handle_exception.call_args.args
    assert code == "f1c2d3e4"
    assert user is None
    assert isinstance(validation_error, ValidationError)
    assert handle_exception.call_args.kwargs == {
        "request_ids": [profile_id, profile_id]
    }


def test_retrieve_seq_fasta_request_rejects_negative_wrap() -> None:
    """Reject negative wrapping widths in FASTA request bodies."""
    with pytest.raises(ValidationError):
        RetrieveSeqFastaRequestBody(
            seq_ids=[uuid4()], wrap=-1, file_name="sequences.fasta"
        )


@pytest.mark.parametrize("request_ids", [None, set(), {UUID(int=1)}])
def test_retrieve_best_seq_forwards_failures(
    seq_api: tuple[Mock, Mock, dict[str, APIRoute]],
    request_ids: set[UUID] | None,
) -> None:
    """Forward dispatch exceptions, including request IDs when provided."""
    app, handle_exception, routes = seq_api
    dispatch_error = RuntimeError("dispatch failed")
    app.handle.side_effect = dispatch_error
    handle_exception.side_effect = LookupError("handled")
    request = RetrieveBestSeqPerSampleRequestBody(sample_ids=request_ids)

    with pytest.raises(LookupError, match="handled"):
        routes["RetrieveBestSeqPerSample"].endpoint(None, request)

    expected_kwargs = {"request_ids": request_ids} if request_ids is not None else {}
    handle_exception.assert_called_once_with(
        "c3f7a9e1", None, dispatch_error, **expected_kwargs
    )
