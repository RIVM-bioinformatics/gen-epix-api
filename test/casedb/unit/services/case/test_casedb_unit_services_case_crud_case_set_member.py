from typing import cast
from uuid import uuid4

import pytest

from gen_epix.casedb.domain import command, exc, model
from gen_epix.casedb.domain.enum import CaseRight
from gen_epix.casedb.domain.policy.abac import BaseCaseAbacPolicy
from gen_epix.casedb.domain.service.abac import BaseAbacService
from gen_epix.casedb.policies.case_abac_policy import CaseAbacPolicy
from gen_epix.casedb.services.case import crud_case_set_member
from gen_epix.commondb.domain.enum import Role
from gen_epix.fastapp import App, CrudOperation, EventTiming
from gen_epix.filter import (
    CompositeFilter,
    EqualsUuidFilter,
    LogicalOperator,
    UuidSetFilter,
)
from test.casedb.unit.services.case.base import BaseCrudTestCase
from test.util.mock_compat import Mock


class TestCaseSetMemberCrud(BaseCrudTestCase):
    def _configure_read(
        self, count: int = 1, return_id: bool = False
    ) -> tuple[Mock, Mock, list[Mock], list[Mock], list[Mock]]:
        cmd = self.create_crud_command(
            operation=CrudOperation.READ_SOME,
            query_filter=object(),
        )
        cmd.return_id = return_id
        cmd.limit = 0
        cmd.offset = 0
        cmd.is_read = Mock(return_value=True)
        cmd.is_read_all = Mock(return_value=False)
        cmd.is_delete_all = Mock(return_value=False)
        cmd.is_update = Mock(return_value=False)
        case_abac = Mock()
        members: list[Mock] = []
        cases: list[Mock] = []
        case_sets: list[Mock] = []
        for _ in range(count):
            case = Mock(spec=model.Case)
            case.id = uuid4()
            case.case_type_id = uuid4()
            case.created_in_data_collection_id = uuid4()
            case_set = Mock(spec=model.CaseSet)
            case_set.id = uuid4()
            case_set.case_type_id = uuid4()
            case_set.created_in_data_collection_id = uuid4()
            member = Mock(spec=model.CaseSetMember)
            member.id = uuid4()
            member.case_id = case.id
            member.case_set_id = case_set.id
            members.append(member)
            cases.append(case)
            case_sets.append(case_set)
        self.service.repository.read_fields.return_value = [
            (case.id, case.case_type_id) for case in cases
        ]
        self.service._retrieve_case_data_collections_map.return_value = {}
        self.service._retrieve_case_set_data_collections_map.return_value = {}
        self.service.app.pdp.is_exempted.return_value = False
        self._configure_access_resolvers(case_abac, cases, case_sets)
        return cmd, case_abac, members, cases, case_sets

    def _configure_access_resolvers(self, case_abac, cases, case_sets):
        def retrieve_cases(
            uow,
            user_id,
            effective_case_abac,
            right,
            _case_type_id,
            case_ids=None,
            **kwargs,
        ):
            case_data_collections = self.service._retrieve_case_data_collections_map(
                uow, user_id, case_ids=case_ids
            )
            accessible_cases = []
            for case in cases:
                if case.id not in case_ids:
                    continue
                collection_ids = case_data_collections.get(case.id, set()) | {
                    case.created_in_data_collection_id
                }
                if effective_case_abac.is_allowed(
                    case.case_type_id,
                    case.created_in_data_collection_id,
                    right,
                    current_data_collection_ids=collection_ids,
                ):
                    accessible_cases.append(case)
            return accessible_cases, False

        def retrieve_case_sets(
            uow,
            user_id,
            _pdp,
            effective_case_abac,
            right,
            case_set_ids=None,
            filter=None,
        ):
            requested_ids = (
                set(filter.members) if filter is not None else set(case_set_ids or [])
            )
            data_collections = self.service._retrieve_case_set_data_collections_map(
                uow, user_id, case_set_ids=requested_ids
            )
            accessible_case_sets = []
            for case_set in case_sets:
                if case_set.id not in requested_ids:
                    continue
                collection_ids = data_collections.get(case_set.id, set()) | {
                    case_set.created_in_data_collection_id
                }
                if effective_case_abac.is_allowed(
                    case_set.case_type_id,
                    case_set.created_in_data_collection_id,
                    right,
                    current_data_collection_ids=collection_ids,
                ):
                    accessible_case_sets.append(case_set)
            return accessible_case_sets

        self.service._retrieve_cases_with_content_right.side_effect = retrieve_cases
        self.service._retrieve_case_sets_with_content_right.side_effect = (
            retrieve_case_sets
        )

    @staticmethod
    def _patch_case_abac(monkeypatch, case_abac: Mock | None) -> None:
        monkeypatch.setattr(
            crud_case_set_member,
            "get_case_abac_from_command",
            Mock(return_value=case_abac),
        )

    def test_read_filters_member_unless_both_parents_are_readable(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, members, cases, case_sets = self._configure_read(count=3)
        case_abac.is_allowed.side_effect = [True, True, True, True, False, False]
        self._patch_case_abac(monkeypatch, case_abac)
        self.service.crud.return_value = members
        case_collection_ids = {uuid4()}
        case_set_collection_ids = {uuid4()}
        self.service._retrieve_case_data_collections_map.return_value = {
            cases[0].id: case_collection_ids
        }
        self.service._retrieve_case_set_data_collections_map.return_value = {
            case_sets[0].id: case_set_collection_ids
        }

        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )

        assert result == [members[0]]
        assert case_abac.is_allowed.call_count == 6
        assert case_abac.is_allowed.call_args_list[0].args == (
            cases[0].case_type_id,
            cases[0].created_in_data_collection_id,
            CaseRight.READ_CASE,
        )
        assert case_abac.is_allowed.call_args_list[0].kwargs[
            "current_data_collection_ids"
        ] == case_collection_ids | {cases[0].created_in_data_collection_id}
        assert case_abac.is_allowed.call_args_list[1].args == (
            cases[1].case_type_id,
            cases[1].created_in_data_collection_id,
            CaseRight.READ_CASE,
        )
        assert case_abac.is_allowed.call_args_list[1].kwargs[
            "current_data_collection_ids"
        ] == {cases[1].created_in_data_collection_id}
        assert case_abac.is_allowed.call_args_list[3].args == (
            case_sets[0].case_type_id,
            case_sets[0].created_in_data_collection_id,
            CaseRight.READ_CASE_SET,
        )
        assert case_abac.is_allowed.call_args_list[3].kwargs[
            "current_data_collection_ids"
        ] == case_set_collection_ids | {case_sets[0].created_in_data_collection_id}

    def test_filtered_id_read_reloads_uuid_ids_and_filters_ids(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, members, cases, case_sets = self._configure_read(
            count=2, return_id=True
        )
        member_ids = [member.id for member in members]
        reload_cmd = Mock()
        cmd.model_copy = Mock(return_value=reload_cmd)
        case_abac.is_allowed.side_effect = [False, True, True, True]
        self._patch_case_abac(monkeypatch, case_abac)
        self.service.crud.side_effect = [member_ids, members]
        self.service.repository.crud.side_effect = [cases, case_sets]

        result = crud_case_set_member._crud_case_set_member_with_abac(
            self.service, self.uow, cmd
        )

        assert result == [member_ids[1]]
        assert cmd.model_copy.call_args.kwargs["update"]["obj_ids"] == member_ids
        assert self.service.crud.call_count == 2

    @pytest.mark.parametrize(
        "operation", [CrudOperation.EXISTS_ONE, CrudOperation.EXISTS_SOME]
    )
    @pytest.mark.parametrize(
        "access", ["allowed", "case_denied", "set_denied", "missing"]
    )
    def test_exists_respects_parent_access_and_missing_ids(
        self, monkeypatch, operation, access
    ):
        _, abac, members, _, _ = self._configure_read()
        member = members[0]
        missing_id = uuid4()
        requested = (
            [member.id, missing_id, member.id]
            if operation == CrudOperation.EXISTS_SOME
            else [member.id]
        )
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=operation,
            obj_ids=(
                requested if operation == CrudOperation.EXISTS_SOME else requested[0]
            ),
        )
        self._patch_case_abac(monkeypatch, abac)
        abac.is_allowed.side_effect = {
            "allowed": [True, True],
            "case_denied": [False, True],
            "set_denied": [True, False],
        }.get(access, [])
        self.service.crud.return_value = [] if access == "missing" else members

        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )

        expected = access == "allowed"
        assert result == (
            expected
            if operation == CrudOperation.EXISTS_ONE
            else [expected, False, expected]
        )
        read_cmd = self.service.crud.call_args.args[0]
        assert read_cmd.operation == CrudOperation.READ_SOME
        assert read_cmd.obj_ids == requested
        assert read_cmd.query_filter is None

    def test_unfiltered_bulk_read_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, _, _, _ = self._configure_read()
        cmd.query_filter = None
        cmd.operation = CrudOperation.READ_ALL
        cmd.is_read_all.return_value = True
        self._patch_case_abac(monkeypatch, case_abac)

        with pytest.raises(exc.InvalidArgumentsError):
            crud_case_set_member._crud_case_set_member_with_abac(
                self.service, self.uow, cmd
            )

        self.service.crud.assert_not_called()

    def test_filtered_bulk_read_by_case_ids_is_allowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.query_filter = UuidSetFilter(
            key="case_id",
            members=frozenset({str(uuid4()), str(uuid4())}),
        )
        cmd.is_read_all.return_value = True
        self._patch_case_abac(monkeypatch, case_abac)
        self.service.crud.return_value = members

        result = crud_case_set_member._crud_case_set_member_with_abac(
            self.service, self.uow, cmd
        )

        assert result == members
        self.service.crud.assert_called_once_with(cmd)

    def test_filtered_bulk_read_by_case_set_and_case_ids_is_allowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.query_filter = CompositeFilter(
            filters=[
                UuidSetFilter(key="case_id", members=frozenset({str(uuid4())})),
                UuidSetFilter(
                    key="case_set_id",
                    members=frozenset({str(uuid4())}),
                ),
            ],
            operator=LogicalOperator.AND,
        )
        cmd.is_read_all.return_value = True
        self._patch_case_abac(monkeypatch, case_abac)
        self.service.crud.return_value = members

        result = crud_case_set_member._crud_case_set_member_with_abac(
            self.service, self.uow, cmd
        )

        assert result == members
        self.service.crud.assert_called_once_with(cmd)

    def test_app_handle_filters_members_for_restricted_case_set_user(self) -> None:
        case = Mock(spec=model.Case)
        case.id = uuid4()
        case.case_type_id = uuid4()
        case.created_in_data_collection_id = uuid4()
        case_set = Mock(spec=model.CaseSet)
        case_set.id = uuid4()
        case_set.case_type_id = uuid4()
        case_set.created_in_data_collection_id = uuid4()
        member = Mock(spec=model.CaseSetMember)
        member.id = uuid4()
        member.case_id = case.id
        member.case_set_id = case_set.id

        case_abac = Mock()
        case_abac.is_allowed.side_effect = [True, False]
        abac_service = Mock(spec=BaseAbacService)
        abac_service.get_case_abac.return_value = case_abac
        case_policy = CaseAbacPolicy(cast(BaseAbacService, abac_service))

        app = App(logger=None)
        for command_class in BaseAbacService.CASE_ABAC_COMMANDS:
            app.register_policy(command_class, case_policy, EventTiming.DURING)
        self.service.app.pdp.is_exempted.return_value = False
        self.service.crud.return_value = [member]
        self.service.repository.read_fields.return_value = [
            (case.id, case.case_type_id)
        ]
        self.service._retrieve_case_data_collections_map.return_value = {}
        self.service._retrieve_case_set_data_collections_map.return_value = {}
        self._configure_access_resolvers(case_abac, [case], [case_set])
        app.register_handler(
            command.CaseSetMemberCrudCommand,
            lambda _cmd: crud_case_set_member.case_service_crud_case_set_member(
                self.service, _cmd
            ),
        )
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=CrudOperation.READ_ALL,
            query_filter=UuidSetFilter(
                key="case_set_id", members=frozenset({case_set.id})
            ),
        )

        assert self.user.roles == {Role.ORG_USER.value}
        assert app.handle(cmd) == []
        abac_service.get_case_abac.assert_called_once_with(cmd)
        assert case_abac.is_allowed.call_count == 2

    @pytest.mark.parametrize(
        ("limit", "offset", "return_id"),
        [
            pytest.param(1, 0, False, id="limit-objects"),
            pytest.param(0, 1, False, id="offset-objects"),
            pytest.param(1, 0, True, id="limit-ids"),
            pytest.param(0, 1, True, id="offset-ids"),
        ],
    )
    def test_filtered_bulk_read_rejects_pagination(
        self,
        monkeypatch: pytest.MonkeyPatch,
        limit: int,
        offset: int,
        return_id: bool,
    ) -> None:
        cmd, case_abac, _, _, _ = self._configure_read(return_id=return_id)
        cmd.operation = CrudOperation.READ_ALL
        cmd.query_filter = UuidSetFilter(
            key="case_set_id", members=frozenset({str(uuid4())})
        )
        cmd.is_read_all.return_value = True
        cmd.limit = limit
        cmd.offset = offset
        self._patch_case_abac(monkeypatch, case_abac)

        with pytest.raises(
            exc.InvalidArgumentsError, match="Pagination is not supported"
        ):
            crud_case_set_member._crud_case_set_member_with_abac(
                self.service, self.uow, cmd
            )

        self.service.crud.assert_not_called()
        self.service.repository.crud.assert_not_called()

    def test_inverted_case_id_filter_is_not_an_allowed_bulk_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, case_abac, _, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.query_filter = UuidSetFilter(
            key="case_id",
            members=frozenset({str(uuid4())}),
            invert=True,
        )
        cmd.is_read_all.return_value = True
        self._patch_case_abac(monkeypatch, case_abac)

        with pytest.raises(exc.InvalidArgumentsError):
            crud_case_set_member._crud_case_set_member_with_abac(
                self.service, self.uow, cmd
            )

        self.service.crud.assert_not_called()

    def test_command_without_case_abac_is_rejected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, _, members, _, _ = self._configure_read()
        self._patch_case_abac(monkeypatch, None)
        self.service.crud.return_value = members

        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member._crud_case_set_member_with_abac(
                self.service, self.uow, cmd
            )
        self.service.crud.assert_not_called()

    @pytest.mark.parametrize(
        ("access_decisions", "is_accessible"),
        [
            pytest.param([True, True], True, id="both-parents-readable"),
            pytest.param([False, True], False, id="case-unreadable"),
            pytest.param([True, False], False, id="case-set-unreadable"),
        ],
    )
    def test_scalar_read_returns_member_only_when_both_parents_are_readable(
        self,
        monkeypatch: pytest.MonkeyPatch,
        access_decisions: list[bool],
        is_accessible: bool,
    ) -> None:
        cmd, case_abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ONE
        cmd.query_filter = None
        cmd.is_read_all.return_value = False
        case_abac.is_allowed.side_effect = access_decisions
        self._patch_case_abac(monkeypatch, case_abac)
        self.service.crud.return_value = members[0]

        result = crud_case_set_member._crud_case_set_member_with_abac(
            self.service, self.uow, cmd
        )

        assert result is (members[0] if is_accessible else None)

    def test_readable_case_id_helper_uses_case_service_subset_resolution(self):
        _, case_abac, _, cases, _ = self._configure_read(count=3)
        case_abac.is_allowed.side_effect = [True, False, True]

        result = crud_case_set_member._get_readable_case_ids(
            self.service,
            self.uow,
            self.user.id,
            case_abac,
            {case.id for case in cases},
        )

        assert result == {cases[0].id, cases[2].id}
        self.service.repository.read_fields.assert_called_once()
        read_fields_call = self.service.repository.read_fields.call_args
        assert read_fields_call.args[2] is model.Case
        assert read_fields_call.args[3] == ["id", "case_type_id"]
        assert read_fields_call.kwargs["filter"].key == "id"
        assert read_fields_call.kwargs["filter"].members == frozenset(
            case.id for case in cases
        )
        assert self.service._retrieve_cases_with_content_right.call_count == 3
        assert all(
            call.kwargs["filter_content"] is False
            and call.kwargs["apply_max_n_cases"] is False
            and call.kwargs["raise_on_no_access"] is False
            for call in self.service._retrieve_cases_with_content_right.call_args_list
        )

    def test_case_set_right_helper_returns_accessible_requested_ids(self):
        _, case_abac, _, _, case_sets = self._configure_read(count=2)
        case_abac.is_allowed.side_effect = [True, False]

        result = crud_case_set_member._get_case_set_ids_with_content_right(
            self.service,
            self.uow,
            self.user.id,
            self.service.app.pdp,
            case_abac,
            CaseRight.WRITE_CASE_SET,
            {case_set.id for case_set in case_sets},
        )

        assert result == {case_sets[0].id}
        call = self.service._retrieve_case_sets_with_content_right.call_args
        assert call.args[4] == CaseRight.WRITE_CASE_SET
        assert call.kwargs["filter"].key == "id"
        assert call.kwargs["filter"].members == frozenset(
            case_set.id for case_set in case_sets
        )

    def test_delete_all_accepts_bounded_membership_id_filter(self, monkeypatch):
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=CrudOperation.DELETE_ALL,
            query_filter=UuidSetFilter(key="id", members=frozenset({uuid4()})),
        )
        self._patch_case_abac(monkeypatch, Mock())

        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )

        assert result == []
        assert self.service.crud.call_count == 2
        assert self.service.crud.call_args_list[0].args[0].operation == (
            CrudOperation.READ_ALL
        )
        assert self.service.crud.call_args_list[1].args[0] is cmd

    def test_delete_all_rejects_missing_bounded_filter(self, monkeypatch):
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user, operation=CrudOperation.DELETE_ALL
        )
        self._patch_case_abac(monkeypatch, Mock())

        with pytest.raises(exc.InvalidArgumentsError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)

        self.service.crud.assert_not_called()

    def test_exempt_dispatch_preserves_admin_crud_behavior(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cmd, _, members, _, _ = self._configure_read()
        self.service.app.pdp.is_exempted.return_value = True
        self.service.crud.return_value = members
        get_case_abac = Mock()
        monkeypatch.setattr(
            crud_case_set_member, "get_case_abac_from_command", get_case_abac
        )

        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )

        assert result == members
        get_case_abac.assert_not_called()

    @pytest.mark.parametrize("key", ["case_id", "case_set_id"])
    @pytest.mark.parametrize(
        "decisions,expected_count",
        [([True, True], 1), ([False, True], 0), ([True, False], 0)],
    )
    def test_bounded_query_preserves_parent_access_checks(
        self, monkeypatch, key, decisions, expected_count
    ):
        cmd, abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.is_read_all.return_value = True
        cmd.query_filter = UuidSetFilter(key=key, members={uuid4()})
        abac.is_allowed.side_effect = decisions
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.return_value = members
        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )
        assert result == members[:expected_count]

    @pytest.mark.parametrize(
        "query_filter",
        [
            pytest.param(
                # Exact filter sent by the UI when removing cases from an event
                CompositeFilter.model_validate(
                    {
                        "filters": [
                            {
                                "invert": False,
                                "key": "case_id",
                                "members": [str(uuid4())],
                                "type": "UUID_SET",
                            },
                            {
                                "invert": False,
                                "key": "case_set_id",
                                "members": [str(uuid4())],
                                "type": "UUID_SET",
                            },
                        ],
                        "operator": "AND",
                        "type": "COMPOSITE",
                    }
                ),
                id="and-case-and-case-set",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[
                        UuidSetFilter(key="case_id", members={uuid4()}),
                        UuidSetFilter(key="id", members={uuid4()}),
                    ],
                    operator=LogicalOperator.OR,
                ),
                id="or-all-children-bounded",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[
                        EqualsUuidFilter(key="case_id", value=uuid4()),
                        UuidSetFilter(key="case_set_id", members={uuid4()}),
                    ],
                    operator=LogicalOperator.OR,
                ),
                id="or-mixed-filter-types-on-parent-keys",
            ),
        ],
    )
    def test_bounded_composite_query_preserves_parent_access_checks(
        self, monkeypatch, query_filter
    ):
        cmd, abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.is_read_all.return_value = True
        cmd.query_filter = query_filter
        abac.is_allowed.side_effect = [True, True]
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.return_value = members
        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )
        assert result == members
        assert abac.is_allowed.call_count == 2

    @pytest.mark.parametrize(
        ("query_filter", "error_type"),
        [
            pytest.param(
                CompositeFilter(
                    filters=[
                        UuidSetFilter(key="name", members={uuid4()}),
                        UuidSetFilter(key="id", members={uuid4()}),
                    ],
                    operator=LogicalOperator.AND,
                ),
                exc.InvalidArgumentsError,
                id="and-one-bounded-child-with-wrong-key",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[
                        UuidSetFilter(key="case_id", members={uuid4()}),
                        UuidSetFilter(key="name", members={uuid4()}),
                    ],
                    operator=LogicalOperator.OR,
                ),
                exc.InvalidArgumentsError,
                id="or-with-unbounded-child",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[
                        UuidSetFilter(key="id", members={uuid4()}),
                        UuidSetFilter(key="case_id", invert=True, members={uuid4()}),
                    ],
                    operator=LogicalOperator.AND,
                ),
                exc.InvalidArgumentsError,
                id="and-without-bounded-child",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[UuidSetFilter(key="case_id", members={uuid4()})],
                    operator=LogicalOperator.AND,
                    invert=True,
                ),
                exc.InvalidArgumentsError,
                id="inverted-and",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[UuidSetFilter(key="case_id", members={uuid4()})],
                    operator=LogicalOperator.NOT,
                ),
                exc.InvalidArgumentsError,
                id="not",
            ),
            pytest.param(
                CompositeFilter(
                    filters=[
                        UuidSetFilter(key="case_id", members={uuid4()}),
                        UuidSetFilter(key="case_set_id", members={uuid4()}),
                    ],
                    operator=LogicalOperator.XOR,
                ),
                exc.InvalidArgumentsError,
                id="xor",
            ),
        ],
    )
    def test_unbounded_composite_query_still_rejected(
        self, monkeypatch, query_filter, error_type
    ):
        cmd, abac, _, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.is_read_all.return_value = True
        cmd.query_filter = query_filter
        self._patch_case_abac(monkeypatch, abac)
        with pytest.raises(error_type):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)
        self.service.crud.assert_not_called()

    @pytest.mark.parametrize("key,invert", [("name", False), ("case_id", True)])
    def test_unbounded_query_still_rejected(self, monkeypatch, key, invert):
        cmd, abac, _, _, _ = self._configure_read()
        cmd.operation = CrudOperation.READ_ALL
        cmd.is_read_all.return_value = True
        cmd.query_filter = UuidSetFilter(key=key, invert=invert, members={uuid4()})
        self._patch_case_abac(monkeypatch, abac)
        with pytest.raises(exc.InvalidArgumentsError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)
        self.service.crud.assert_not_called()

    @pytest.mark.parametrize(
        "decisions,allowed",
        [([True, True], True), ([False, True], False), ([True, False], False)],
    )
    def test_create_requires_readable_case_and_writable_set_before_persisting(
        self, monkeypatch, decisions, allowed
    ):
        cmd, abac, members, _, _ = self._configure_read()
        members[0].id = None
        cmd.operation = CrudOperation.CREATE_SOME
        cmd.is_create.return_value = True
        cmd.is_read.return_value = False
        cmd.get_objs.return_value = members
        abac.is_allowed.side_effect = decisions
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.return_value = members
        if allowed:
            assert (
                crud_case_set_member.case_service_crud_case_set_member(
                    self.service, cmd
                )
                == members
            )
            self.service.crud.assert_called_once_with(cmd)
            assert abac.is_allowed.call_args_list[1].args[2] == CaseRight.WRITE_CASE_SET
            self.service._verify_case_set_member_case_type.assert_called_once_with(
                cmd.user, members
            )
        else:
            with pytest.raises(exc.UnauthorizedAuthError):
                crud_case_set_member.case_service_crud_case_set_member(
                    self.service, cmd
                )
            self.service.crud.assert_not_called()
            self.service._verify_case_set_member_case_type.assert_not_called()

    def test_authorized_create_validates_case_type_before_persisting(self, monkeypatch):
        cmd, abac, members, _, _ = self._configure_read()
        cmd.operation = CrudOperation.CREATE_SOME
        cmd.is_create.return_value = True
        cmd.is_read.return_value = False
        cmd.get_objs.return_value = members
        abac.is_allowed.return_value = True
        self._patch_case_abac(monkeypatch, abac)
        self.service._verify_case_set_member_case_type.side_effect = (
            exc.InvalidArgumentsError("3e11edd5", "Different case type")
        )

        with pytest.raises(exc.InvalidArgumentsError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)

        self.service.crud.assert_not_called()

    @pytest.mark.parametrize("shared", [False, True])
    def test_real_query_command_and_abac_resolve_shared_private_origin_data(
        self, shared
    ):
        _, _, members, cases, case_sets = self._configure_read()
        case_type_id = cases[0].case_type_id
        case_sets[0].case_type_id = case_type_id
        national_id = uuid4()
        access = model.CaseTypeAccessAbac(
            case_type_id=case_type_id,
            data_collection_id=national_id,
            is_private=False,
            add_case=False,
            remove_case=False,
            add_case_set=False,
            remove_case_set=False,
            read_col_ids={uuid4()},
            write_col_ids=set(),
            read_case_set=True,
            write_case_set=False,
        )
        abac = model.CaseAbac(
            is_full_access=False,
            case_type_access_abacs={case_type_id: {national_id: access}},
            case_type_share_abacs={},
        )
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=CrudOperation.READ_ALL,
            query_filter=UuidSetFilter(key="case_id", members={cases[0].id}),
        )
        assert type(cmd) in BaseAbacService.CASE_ABAC_COMMANDS
        abac_service = Mock()
        abac_service.get_case_abac.return_value = abac
        cmd._policies.append(BaseCaseAbacPolicy(abac_service))
        self.service.crud.return_value = members
        self.service._retrieve_case_data_collections_map.return_value = {
            cases[0].id: {national_id} if shared else set()
        }
        self.service._retrieve_case_set_data_collections_map.return_value = {
            case_sets[0].id: {national_id}
        }
        assert crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        ) == (members if shared else [])

    def test_mixed_create_batch_is_rejected_before_any_member_is_written(
        self, monkeypatch
    ):
        cmd, abac, members, _, _ = self._configure_read(count=2)
        cmd.operation = CrudOperation.CREATE_SOME
        cmd.is_create.return_value = True
        cmd.is_read.return_value = False
        cmd.get_objs.return_value = members
        abac.is_allowed.side_effect = [True, True, True, False]
        self._patch_case_abac(monkeypatch, abac)
        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)
        self.service.crud.assert_not_called()
        self.service._verify_case_set_member_case_type.assert_not_called()

    @pytest.mark.parametrize(
        ("operation", "delete_one"),
        [(CrudOperation.DELETE_ONE, True), (CrudOperation.DELETE_SOME, False)],
    )
    def test_delete_requires_both_rights_before_deleting(
        self, monkeypatch, operation, delete_one
    ):
        _, abac, members, _, _ = self._configure_read(count=2)
        members_to_delete = members[:1] if delete_one else members
        member_ids = [member.id for member in members_to_delete]
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=operation,
            obj_ids=member_ids[0] if delete_one else member_ids,
        )
        abac.is_allowed.return_value = True
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.side_effect = [members_to_delete, member_ids]

        result = crud_case_set_member.case_service_crud_case_set_member(
            self.service, cmd
        )

        assert result == member_ids
        assert self.service.crud.call_count == 2
        read_cmd = self.service.crud.call_args_list[0].args[0]
        assert read_cmd.operation == CrudOperation.READ_SOME
        assert read_cmd.obj_ids == member_ids
        assert self.service.crud.call_args_list[1].args[0] is cmd
        checked_rights = [call.args[2] for call in abac.is_allowed.call_args_list]
        case_set_checks = checked_rights[-len(members_to_delete) :]
        case_checks = checked_rights[: -len(members_to_delete)]
        assert case_checks
        assert all(right == CaseRight.READ_CASE for right in case_checks)
        assert case_set_checks == [CaseRight.WRITE_CASE_SET] * len(members_to_delete)

    @pytest.mark.parametrize(
        "access_decisions",
        [
            [False, True, True, True],
            [True, True, False, True],
            [True, False, True, True],
        ],
        ids=["case-unreadable", "event-not-writable", "mixed-batch"],
    )
    def test_delete_rejects_any_member_without_both_rights(
        self, monkeypatch, access_decisions
    ):
        _, abac, members, _, _ = self._configure_read(count=2)
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=CrudOperation.DELETE_SOME,
            obj_ids=[member.id for member in members],
        )
        abac.is_allowed.side_effect = access_decisions
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.return_value = members

        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)

        assert self.service.crud.call_count == 1
        assert self.service.crud.call_args.args[0].operation == CrudOperation.READ_SOME

    def test_delete_rejects_missing_member_before_deleting(self, monkeypatch):
        _, abac, members, _, _ = self._configure_read()
        requested_ids = [members[0].id, uuid4()]
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user,
            operation=CrudOperation.DELETE_SOME,
            obj_ids=requested_ids,
        )
        self._patch_case_abac(monkeypatch, abac)
        self.service.crud.return_value = members

        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)

        assert self.service.crud.call_count == 1
        self.service.repository.crud.assert_not_called()

    def test_delete_rejects_empty_selection(self, monkeypatch):
        cmd = command.CaseSetMemberCrudCommand(
            user=self.user, operation=CrudOperation.DELETE_SOME, obj_ids=[]
        )
        self._patch_case_abac(monkeypatch, Mock())

        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member.case_service_crud_case_set_member(self.service, cmd)

        self.service.crud.assert_not_called()

    @pytest.mark.parametrize("operation", [CrudOperation.UPDATE_ONE])
    def test_delete_all_and_update_remain_forbidden(self, monkeypatch, operation):
        cmd, abac, _, _, _ = self._configure_read()
        cmd.operation = operation
        cmd.is_read.return_value = False
        cmd.is_create.return_value = False
        self._patch_case_abac(monkeypatch, abac)

        with pytest.raises(exc.UnauthorizedAuthError):
            crud_case_set_member._crud_case_set_member_with_abac(
                self.service, self.uow, cmd
            )

        self.service.crud.assert_not_called()
