"""Unit tests for CaseDB policy decision point helpers."""

# Pytest resolves these names as fixtures when injecting test arguments.
# pylint: disable=redefined-outer-name

from collections.abc import Iterable
from typing import Literal
from uuid import UUID

import pytest

from gen_epix.casedb.domain import command, enum, model
from gen_epix.casedb.domain.policy.abac import BaseCaseAbacPolicy
from gen_epix.casedb.domain.policy.pdp import BasePolicyDecisionPoint
from gen_epix.fastapp import OnException

# Ruff treats local test helpers as first-party imports; Pylint treats ``test`` as stdlib.
# pylint: disable=wrong-import-order
from test.util.mock_compat import Mock

# pylint: enable=wrong-import-order


class _ConcretePolicyDecisionPoint(BasePolicyDecisionPoint):
    def is_exempted(self, cmd: command.Command) -> bool:
        return bool(getattr(cmd, "exempted", False))

    def is_allowed(self, cmd: command.Command) -> bool:
        return False

    def is_readable_columns_for_data_collections(
        self,
        complete_case_type: model.CompleteCaseType,
        data_collection_ids: frozenset[UUID],
        col_ids: frozenset[UUID],
    ) -> bool:
        return True

    def is_writable_columns_for_data_collections(
        self,
        complete_case_type: model.CompleteCaseType,
        data_collection_ids: frozenset[UUID],
        col_ids: frozenset[UUID],
    ) -> bool:
        return True

    def filter_case_ids(
        self,
        cmd: command.CaseCrudCommand | command.CaseIdentifierCrudCommand,
        case_data_collection_ids: Iterable[tuple[UUID, UUID, frozenset[UUID]]],
        right: enum.CaseRight,
        on_filtered: Literal[OnException.SKIP, OnException.RAISE] = OnException.RAISE,
    ) -> Iterable[UUID]:
        return ()

    def filter_case_set_ids(
        self,
        cmd: command.CaseSetCrudCommand,
        case_set_data_collection_ids: Iterable[tuple[UUID, UUID, frozenset[UUID]]],
        right: enum.CaseRight,
        on_filtered: Literal[OnException.SKIP, OnException.RAISE] = OnException.RAISE,
    ) -> Iterable[UUID]:
        return ()


@pytest.fixture
def abac_service() -> Mock:
    """Provide a mock ABAC service for the policy decision point."""

    return Mock()


@pytest.fixture
def pdp(abac_service: Mock) -> _ConcretePolicyDecisionPoint:
    """Provide a concrete policy decision point backed by the mock service."""

    return _ConcretePolicyDecisionPoint(abac_service)


def _assert_ref_data_access_requested(
    abac_service: Mock, user: model.User | None
) -> None:
    abac_service.retrieve_ref_data_access.assert_called_once()
    access_command = abac_service.retrieve_ref_data_access.call_args.args[0]
    assert isinstance(access_command, command.RetrieveRefDataAccessCommand)
    assert access_command.user is user


@pytest.mark.parametrize(
    (
        "filter_method",
        "access_method",
        "field_argument",
        "field_name",
        "requires_policy_context",
    ),
    [
        (
            "get_case_type_id_filter",
            "get_case_type_filter",
            "case_type_id_field_name",
            "case_type_key",
            False,
        ),
        (
            "get_col_id_filter",
            "get_col_filter",
            "col_id_field_name",
            "col_key",
            True,
        ),
        (
            "get_col_set_id_filter",
            "get_col_set_filter",
            "col_set_id_field_name",
            "col_set_key",
            True,
        ),
        (
            "get_dim_id_filter",
            "get_dim_filter",
            "dim_id_field_name",
            "dim_key",
            False,
        ),
        (
            "get_ref_col_id_filter",
            "get_ref_col_filter",
            "ref_col_id_field_name",
            "ref_col_key",
            False,
        ),
        (
            "get_ref_dim_id_filter",
            "get_ref_dim_filter",
            "ref_dim_id_field_name",
            "ref_dim_key",
            False,
        ),
    ],
    ids=[
        "case-type",
        "column",
        "column-set",
        "dimension",
        "ref-column",
        "ref-dim",
    ],
)
# The parametrized contract requires each method/field dimension as an argument.
# pylint: disable=too-many-arguments,too-many-positional-arguments
def test_filter_helpers_forward_field_names(
    pdp: _ConcretePolicyDecisionPoint,
    abac_service: Mock,
    filter_method: str,
    access_method: str,
    field_argument: str,
    field_name: str,
    requires_policy_context: bool,
) -> None:
    """Forward each requested field name to its matching access filter."""

    policies = [BaseCaseAbacPolicy(abac_service)] if requires_policy_context else []
    cmd = Mock(exempted=False, user=None, _policies=policies)
    access = abac_service.retrieve_ref_data_access.return_value
    expected_filter = object()
    getattr(access, access_method).return_value = expected_filter

    result = getattr(pdp, filter_method)(cmd, **{field_argument: field_name})

    assert result is expected_filter
    if requires_policy_context:
        abac_service.retrieve_ref_data_access.assert_called_once_with(cmd)
    else:
        _assert_ref_data_access_requested(abac_service, cmd.user)
    getattr(access, access_method).assert_called_once_with(field_name)


def test_filter_helpers_return_none_for_exempt_command(
    pdp: _ConcretePolicyDecisionPoint, abac_service: Mock
) -> None:
    """Return no filters for commands exempt from ABAC."""

    cmd = Mock(exempted=True, _policies=[])

    assert pdp.get_dim_id_filter(cmd) is None
    assert pdp.get_col_set_id_filter(cmd) is None
    assert pdp.get_col_id_filter(cmd) is None
    abac_service.retrieve_ref_data_access.assert_not_called()


def test_col_filter_returns_none_for_nested_command_without_policy_context(
    pdp: _ConcretePolicyDecisionPoint, abac_service: Mock
) -> None:
    """Avoid resolving reference access outside a policy context."""

    cmd = Mock(exempted=False, _policies=[])

    assert pdp.get_col_id_filter(cmd, col_id_field_name="col_id") is None
    abac_service.retrieve_ref_data_access.assert_not_called()


def test_filter_helper_preserves_none_result(
    pdp: _ConcretePolicyDecisionPoint, abac_service: Mock
) -> None:
    """Preserve a missing filter returned by the reference access object."""

    cmd = Mock(exempted=False, user=None)
    abac_service.retrieve_ref_data_access.return_value.get_dim_filter.return_value = (
        None
    )

    assert pdp.get_dim_id_filter(cmd) is None


def test_case_abac_and_ref_data_access_delegate_to_service(
    pdp: _ConcretePolicyDecisionPoint, abac_service: Mock
) -> None:
    """Delegate case and reference-data access lookups to the service."""

    cmd = Mock(user=None)

    assert pdp.get_case_abac(cmd) is abac_service.get_case_abac.return_value
    assert (
        pdp.get_ref_data_access(cmd)
        is abac_service.retrieve_ref_data_access.return_value
    )
    abac_service.get_case_abac.assert_called_once_with(cmd)
    _assert_ref_data_access_requested(abac_service, cmd.user)
