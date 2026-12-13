"""Unit tests for ColSetMember CRUD access control."""

import pytest

from gen_epix.casedb.services.case import crud_col_set_member
from gen_epix.fastapp import CrudOperation

# Ruff treats local test helpers as first-party imports; Pylint treats ``test`` as stdlib.
# pylint: disable=wrong-import-order
from test.casedb.unit.services.case.base import BaseCrudTestCase
from test.util.mock_compat import patch

# pylint: enable=wrong-import-order


class TestColSetMemberCrud(BaseCrudTestCase):
    """Test CRUD delegation for column-set members."""

    @pytest.mark.parametrize(
        "operation",
        [
            CrudOperation.CREATE_ONE,
            CrudOperation.READ_ALL,
            CrudOperation.UPDATE_ONE,
            CrudOperation.DELETE_ONE,
            CrudOperation.DELETE_ALL,
        ],
        ids=["create", "read", "update", "delete", "delete-all"],
    )
    def test_exempt_crud_calls_cascade_and_returns_result(
        self, operation: CrudOperation
    ) -> None:
        """Cascade exempt CRUD operations and preserve their result."""

        cmd = self.create_crud_command(operation)
        expected_result = object()
        self.service.crud.return_value = expected_result
        self.service.app.pdp.is_exempted.return_value = True

        with patch(
            f"{crud_col_set_member.__name__}._crud_cascade_delete"
        ) as cascade_mock:
            retval = crud_col_set_member.case_service_crud_col_set_member(
                self.service, cmd
            )

        assert retval is expected_result
        self.service.repository.uow.assert_called_once_with()
        self.uow.__enter__.assert_called_once_with()
        self.uow.__exit__.assert_called_once_with(None, None, None)
        self.service.app.pdp.is_exempted.assert_called_once_with(cmd)
        cascade_mock.assert_called_once_with(self.service, self.uow, cmd)
        self.service.crud.assert_called_once_with(cmd)
        self.service.app.pdp.get_col_id_filter.assert_not_called()

    def test_cascade_failure_propagates_without_crud(self) -> None:
        """Propagate cascade errors without invoking CRUD."""

        cmd = self.create_crud_command(CrudOperation.DELETE_ONE)
        error = RuntimeError("cascade failed")
        self.service.app.pdp.is_exempted.return_value = True

        with (
            patch(
                f"{crud_col_set_member.__name__}._crud_cascade_delete",
                side_effect=error,
            ) as cascade_mock,
            pytest.raises(RuntimeError, match="cascade failed") as exc_info,
        ):
            crud_col_set_member.case_service_crud_col_set_member(self.service, cmd)

        assert exc_info.value is error
        cascade_mock.assert_called_once_with(self.service, self.uow, cmd)
        self.service.crud.assert_not_called()

    def test_without_abac_delegates_to_crud(self) -> None:
        """Delegate exempt commands directly to the service CRUD method."""

        cmd = self.create_crud_command(CrudOperation.READ_ALL)
        expected_result = object()
        self.service.crud.return_value = expected_result
        retval = crud_col_set_member._crud_col_set_member_without_abac(  # pylint: disable=protected-access
            self.service, cmd
        )

        assert retval is expected_result
        self.service.crud.assert_called_once_with(cmd)

    def test_with_abac_passes_col_set_filter_to_crud_helper(self) -> None:
        """Pass the accessible-column filter to the CRUD helper."""

        cmd = self.create_crud_command(CrudOperation.READ_ALL)
        access_filter = object()
        self.service.app.pdp.get_col_id_filter.return_value = access_filter
        expected_result = object()

        with (
            patch(
                f"{crud_col_set_member.__name__}.crud_with_access_filter",
                return_value=expected_result,
            ) as crud_mock,
        ):
            retval = crud_col_set_member._crud_col_set_member_with_abac(  # pylint: disable=protected-access
                self.service, self.uow, cmd
            )

        assert retval is expected_result
        self.service.app.pdp.get_col_id_filter.assert_called_once_with(
            cmd, col_id_field_name="col_id"
        )
        crud_mock.assert_called_once_with(self.service, self.uow, cmd, access_filter)

    def test_nonexempt_dispatch_filters_members_without_cascading(self) -> None:
        """Use the ABAC helper without cascading for constrained commands."""

        cmd = self.create_crud_command(CrudOperation.READ_ALL)
        expected_result = object()
        self.service.app.pdp.is_exempted.return_value = False

        with (
            patch(
                f"{crud_col_set_member.__name__}._crud_cascade_delete"
            ) as cascade_mock,
            patch(
                f"{crud_col_set_member.__name__}._crud_col_set_member_with_abac",
                return_value=expected_result,
            ) as with_abac_mock,
        ):
            result = crud_col_set_member.case_service_crud_col_set_member(
                self.service, cmd
            )

        assert result is expected_result
        self.service.app.pdp.is_exempted.assert_called_once_with(cmd)
        cascade_mock.assert_not_called()
        with_abac_mock.assert_called_once_with(self.service, self.uow, cmd)

    def test_with_abac_rejects_non_read_operation(self) -> None:
        """Reject writes before resolving an access filter."""

        cmd = self.create_crud_command(CrudOperation.CREATE_ONE)

        with pytest.raises(AssertionError, match="Not a read operation"):
            crud_col_set_member._crud_col_set_member_with_abac(  # pylint: disable=protected-access
                self.service, self.uow, cmd
            )

        self.service.app.pdp.get_col_id_filter.assert_not_called()
