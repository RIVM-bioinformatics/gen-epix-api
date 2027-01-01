"""Unit tests for non-persistable CaseDB domain models."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from gen_epix.casedb.domain.model.case.non_persistable import (
    BaseCaseRights,
    CaseOmopdbCohortTrace,
    CaseQuery,
    CaseQueryResult,
    CaseRights,
    CaseSeqDistance,
    CaseSetQuery,
    CaseSetRights,
    CaseStats,
    RefDataAccess,
    SimilarCase,
)
from gen_epix.commondb.domain.literal import NULL_ID
from gen_epix.filter import CompositeFilter
from gen_epix.filter.date_range import DateRangeFilter
from gen_epix.filter.datetime_range import DatetimeRangeFilter
from gen_epix.filter.exists import ExistsFilter
from gen_epix.filter.uuid_set import UuidSetFilter

NOW = datetime(2024, 5, 1, 12, 0, 0)

REF_FILTER_METHODS = [
    ("get_case_type_set_filter", "case_type_set_ids"),
    ("get_case_type_filter", "case_type_ids"),
    ("get_col_set_filter", "col_set_ids"),
    ("get_col_filter", "col_ids"),
    ("get_dim_filter", "dim_ids"),
    ("get_ref_dim_filter", "ref_dim_ids"),
    ("get_ref_col_filter", "ref_col_ids"),
]

REF_DATA_ACCESS_SET_ATTRIBUTES = [
    "case_type_set_ids",
    "case_type_ids",
    "col_set_ids",
    "col_ids",
    "dim_ids",
    "ref_dim_ids",
    "ref_col_ids",
]


def _uuid_filter(key: str = "id") -> CompositeFilter:
    return CompositeFilter(filters=[UuidSetFilter(key=key, members={uuid4()})])


def _base_rights_kwargs() -> dict:
    return {
        "created_in_data_collection_id": uuid4(),
        "case_type_id": uuid4(),
        "data_collection_ids": {uuid4()},
        "is_full_access": False,
        "add_data_collection_ids": set(),
        "remove_data_collection_ids": set(),
        "can_delete": False,
        "shared_in_data_collection_ids": set(),
    }


class TestCaseStats:
    """Validate CaseStats model defaults and constraints."""

    def test_defaults_are_empty(self) -> None:
        """Use empty statistics when no counts or dates are provided."""

        stats = CaseStats(case_type_id=uuid4())
        assert stats.n_cases == 0
        assert stats.n_own_cases == 0
        assert stats.case_set_id is None
        assert stats.first_case_date is None
        assert stats.last_case_date is None

    @pytest.mark.parametrize(
        "first, last",
        [
            pytest.param(NOW, NOW, id="equal-dates"),
            pytest.param(NOW, NOW + timedelta(days=1), id="ordered-dates"),
        ],
    )
    @pytest.mark.parametrize("n_own_cases", [0, 3], ids=["none-own", "all-own"])
    def test_valid_non_empty(
        self, first: datetime, last: datetime, n_own_cases: int
    ) -> None:
        """Accept populated statistics with valid date and count combinations."""

        stats = CaseStats(
            case_type_id=uuid4(),
            n_cases=3,
            n_own_cases=n_own_cases,
            first_case_date=first,
            last_case_date=last,
        )
        assert stats.first_case_date == first
        assert stats.last_case_date == last

    @pytest.mark.parametrize(
        "kwargs, message",
        [
            pytest.param(
                {
                    "n_cases": 1,
                    "n_own_cases": 2,
                    "first_case_date": NOW,
                    "last_case_date": NOW,
                },
                "n_own_cases cannot be greater",
                id="own-exceeds-total",
            ),
            pytest.param(
                {"first_case_date": NOW},
                "must be None",
                id="empty-with-first-date",
            ),
            pytest.param(
                {"last_case_date": NOW},
                "must be None",
                id="empty-with-last-date",
            ),
            pytest.param(
                {"n_cases": 1},
                "must be provided",
                id="non-empty-without-dates",
            ),
            pytest.param(
                {"n_cases": 1, "first_case_date": NOW},
                "must be provided",
                id="non-empty-without-last",
            ),
            pytest.param(
                {"n_cases": 1, "last_case_date": NOW},
                "must be provided",
                id="non-empty-without-first",
            ),
            pytest.param(
                {
                    "n_cases": 2,
                    "first_case_date": NOW + timedelta(seconds=1),
                    "last_case_date": NOW,
                },
                "must be before or equal",
                id="dates-reversed",
            ),
            pytest.param(
                {
                    "n_cases": 1,
                    "first_case_date": NOW,
                    "last_case_date": NOW.replace(tzinfo=UTC),
                },
                "matching timezone awareness",
                id="naive-first-aware-last",
            ),
            pytest.param(
                {
                    "n_cases": 1,
                    "first_case_date": NOW.replace(tzinfo=UTC),
                    "last_case_date": NOW,
                },
                "matching timezone awareness",
                id="aware-first-naive-last",
            ),
            pytest.param({"n_cases": -1}, "greater than or equal", id="negative-total"),
            pytest.param(
                {"n_own_cases": -1}, "greater than or equal", id="negative-own"
            ),
        ],
    )
    def test_invalid_combinations(self, kwargs: dict, message: str) -> None:
        """Reject invalid CaseStats counts and date combinations."""

        with pytest.raises(ValidationError, match=message):
            CaseStats(case_type_id=uuid4(), **kwargs)

    def test_entity_is_not_persistable(self) -> None:
        """Register CaseStats as a non-persistable entity."""

        assert CaseStats.ENTITY.persistable is False
        assert CaseStats.ENTITY.snake_case_plural_name == "case_set_stats"


class TestCaseQuery:
    """Validate CaseQuery model inputs and nested filters."""

    def test_defaults(self) -> None:
        """Populate optional CaseQuery fields with their defaults."""

        case_type_id = uuid4()
        query = CaseQuery(case_type_id=case_type_id)
        assert query.case_type_id == case_type_id
        assert query.label is None
        assert query.case_set_ids is None
        assert query.datetime_range_filter is None
        assert query.filter is None
        assert query.id is None

    def test_all_fields(self) -> None:
        """Preserve all provided CaseQuery fields."""

        case_set_ids = {uuid4(), uuid4()}
        range_filter = DatetimeRangeFilter(key="date", lower_bound=NOW)
        composite = _uuid_filter()
        query = CaseQuery(
            label="q",
            case_type_id=uuid4(),
            case_set_ids=case_set_ids,
            datetime_range_filter=range_filter,
            filter=composite,
        )
        assert query.case_set_ids == case_set_ids
        assert query.datetime_range_filter == range_filter
        assert query.filter == composite

    def test_accepts_nested_composite_filter_payload(self) -> None:
        """Parse nested composite filters and match rows correctly."""

        query = CaseQuery.model_validate(
            {
                "case_type_id": uuid4(),
                "filter": {
                    "filters": [
                        {
                            "filters": [
                                {
                                    "key": "date",
                                    "lower_bound": "2005-07-01",
                                    "lower_bound_censor": ">=",
                                    "type": "DATE_RANGE",
                                },
                                {
                                    "invert": True,
                                    "key": "date",
                                    "type": "EXISTS",
                                },
                            ],
                            "operator": "OR",
                            "type": "COMPOSITE",
                        },
                    ],
                    "operator": "AND",
                    "type": "COMPOSITE",
                },
            }
        )

        assert query.filter is not None
        nested_filter = query.filter.filters[0]
        assert isinstance(nested_filter, CompositeFilter)
        assert nested_filter.operator.value == "OR"
        assert isinstance(nested_filter.filters[0], DateRangeFilter)
        assert isinstance(nested_filter.filters[1], ExistsFilter)

        def map_date(value: Any) -> Any:
            return (
                datetime.fromisoformat(value).date()
                if isinstance(value, str)
                else value
            )

        assert list(
            query.filter.match_rows(
                [
                    {"date": "2005-07-01"},
                    {"date": None},
                    {"date": "2005-06-30"},
                ],
                map_fn={"date": map_date},
            )
        ) == [True, True, False]

    def test_rejects_case_query_filter_beyond_maximum_composite_depth(self) -> None:
        """Reject CaseQuery filters nested beyond the supported depth."""

        leaf_filter = {
            "key": "date",
            "type": "EXISTS",
        }
        too_deep_filter = {
            "filters": [
                {
                    "filters": [
                        {
                            "filters": [leaf_filter],
                            "operator": "OR",
                            "type": "COMPOSITE",
                        }
                    ],
                    "operator": "AND",
                    "type": "COMPOSITE",
                }
            ],
            "operator": "AND",
            "type": "COMPOSITE",
        }

        with pytest.raises(
            ValidationError,
            match="Case query composite filters may be nested at most 2 levels deep",
        ):
            CaseQuery.model_validate(
                {
                    "case_type_id": uuid4(),
                    "filter": too_deep_filter,
                }
            )

    def test_requires_case_type_id(self) -> None:
        """Require a CaseType ID when constructing a CaseQuery."""

        with pytest.raises(ValidationError):
            CaseQuery()  # type: ignore[call-arg]


class TestCaseSetQuery:
    """Validate CaseSetQuery model inputs and filter depth."""

    def test_valid(self) -> None:
        """Accept a CaseSetQuery with a label and valid filter."""

        composite = _uuid_filter()
        query = CaseSetQuery(label="x", filter=composite)
        assert query.label == "x"
        assert query.filter == composite

    def test_rejects_filter_beyond_maximum_composite_depth(self) -> None:
        """Reject a CaseSetQuery filter nested beyond the supported depth."""

        nested_filter = CompositeFilter(filters=[_uuid_filter()])

        with pytest.raises(
            ValidationError,
            match="Case set query composite filters may be nested at most 1 levels deep",
        ):
            CaseSetQuery(label="x", filter=nested_filter)

    @pytest.mark.parametrize(
        "label, with_filter",
        [
            pytest.param("x", False, id="missing-filter"),
            pytest.param(None, True, id="none-label"),
        ],
    )
    def test_invalid(self, label: str | None, with_filter: bool) -> None:
        """Reject a missing label or a missing filter."""

        kwargs: dict = {"label": label}
        if with_filter:
            kwargs["filter"] = _uuid_filter()
        with pytest.raises(ValidationError):
            CaseSetQuery(**kwargs)


class TestCaseRights:
    """Validate case and case-set rights models."""

    def test_base_rights_requires_all_fields(self) -> None:
        """Require every declared BaseCaseRights field."""

        kwargs = _base_rights_kwargs()
        assert BaseCaseRights(**kwargs).can_delete is False
        for key in kwargs:
            incomplete = {k: v for k, v in kwargs.items() if k != key}
            with pytest.raises(ValidationError):
                BaseCaseRights(**incomplete)

    def test_case_rights(self) -> None:
        """Retain CaseRights fields and non-persistable metadata."""

        case_id = uuid4()
        col_id = uuid4()
        rights = CaseRights(
            **_base_rights_kwargs(),
            case_id=case_id,
            read_col_ids={col_id},
            write_col_ids=set(),
        )
        assert rights.case_id == case_id
        assert rights.read_col_ids == {col_id}
        assert rights.write_col_ids == set()
        assert CaseRights.NAME == "CaseRights"
        assert CaseRights.ENTITY.persistable is False

    def test_case_rights_requires_col_ids(self) -> None:
        """Require read and write Col IDs for CaseRights."""
        base_rights_kwargs = _base_rights_kwargs()
        case_id = uuid4()

        with pytest.raises(ValidationError):
            CaseRights(**base_rights_kwargs, case_id=case_id)  # type: ignore

    def test_case_set_rights(self) -> None:
        """Retain CaseSetRights fields and non-persistable metadata."""

        case_set_id = uuid4()
        rights = CaseSetRights(
            **_base_rights_kwargs(),
            case_set_id=case_set_id,
            read_case_set=True,
            write_case_set=False,
        )
        assert rights.case_set_id == case_set_id
        assert rights.read_case_set is True
        assert rights.write_case_set is False
        assert CaseSetRights.NAME == "CaseSetRights"
        assert CaseSetRights.ENTITY.persistable is False

    def test_case_set_rights_requires_flags(self) -> None:
        """Require read and write flags for CaseSetRights."""
        base_rights_kwargs = _base_rights_kwargs()
        case_set_id = uuid4()

        with pytest.raises(ValidationError):
            CaseSetRights(**base_rights_kwargs, case_set_id=case_set_id)  # type: ignore


class TestCaseQueryResult:
    """Validate CaseQueryResult content and required fields."""

    @pytest.mark.parametrize(
        "case_ids", [[], [uuid4()], [uuid4(), uuid4()]], ids=["empty", "one", "many"]
    )
    def test_valid(self, case_ids: list) -> None:
        """Accept results containing zero or more case IDs."""

        query = CaseQuery(case_type_id=uuid4())
        result = CaseQueryResult(
            case_query=query, case_ids=case_ids, is_max_results_exceeded=False
        )
        assert result.case_query == query
        assert result.case_ids == case_ids
        assert result.is_max_results_exceeded is False

    def test_missing_flag_is_invalid(self) -> None:
        """Require the max-results-exceeded flag."""

        with pytest.raises(ValidationError):
            CaseQueryResult(case_query=CaseQuery(case_type_id=uuid4()), case_ids=[])  # type: ignore[call-arg]


class TestCaseOmopdbCohortTrace:
    """Validate the cohort-trace null-state helper."""

    @pytest.mark.parametrize(
        "cohort_id, cohort_definition_id, expected",
        [
            pytest.param(NULL_ID, NULL_ID, True, id="both-null"),
            pytest.param(uuid4(), NULL_ID, False, id="only-definition-null"),
            pytest.param(NULL_ID, uuid4(), False, id="only-cohort-null"),
            pytest.param(uuid4(), uuid4(), False, id="neither-null"),
        ],
    )
    def test_is_null(self, cohort_id, cohort_definition_id, expected: bool) -> None:
        """Identify traces whose cohort identifiers are both null."""

        link = CaseOmopdbCohortTrace(
            case_id=uuid4(),
            cohort_id=cohort_id,
            cohort_definition_id=cohort_definition_id,
        )
        assert link.is_null() is expected

    def test_requires_ids(self) -> None:
        """Require cohort and case identifiers."""

        with pytest.raises(ValidationError):
            CaseOmopdbCohortTrace(case_id=uuid4())  # type: ignore[call-arg]


class TestRefDataAccess:
    """Validate RefDataAccess defaults and filter helpers."""

    def test_defaults_are_independent_empty_sets(self) -> None:
        """Create independent empty sets for omitted access scopes."""

        first = RefDataAccess(user_id=None, is_full_access=False)
        second = RefDataAccess(user_id=uuid4(), is_full_access=False)
        for attr in REF_DATA_ACCESS_SET_ATTRIBUTES:
            assert getattr(first, attr) == set()
        first.case_type_ids.add(uuid4())
        assert second.case_type_ids == set()

    def test_requires_user_id_and_full_access(self) -> None:
        """Require user and full-access state during construction."""

        with pytest.raises(ValidationError):
            RefDataAccess(is_full_access=False)  # type: ignore[call-arg]
        with pytest.raises(ValidationError):
            RefDataAccess(user_id=None)  # type: ignore[call-arg]

    @pytest.mark.parametrize("method, attr", REF_FILTER_METHODS)
    def test_full_access_returns_none(self, method: str, attr: str) -> None:
        """Return no filter when the user has full reference-data access."""

        access = RefDataAccess(
            user_id=uuid4(), is_full_access=True, **{attr: {uuid4()}}
        )
        assert getattr(access, method)("field") is None

    @pytest.mark.parametrize("method, attr", REF_FILTER_METHODS)
    def test_restricted_returns_member_filter(self, method: str, attr: str) -> None:
        """Filter restricted access to the configured members."""

        members = {uuid4(), uuid4()}
        access = RefDataAccess(user_id=uuid4(), is_full_access=False, **{attr: members})
        result = getattr(access, method)("field")
        assert isinstance(result, UuidSetFilter)
        assert result.key == "field"
        assert result.members == members

    @pytest.mark.parametrize("method", [m for m, _ in REF_FILTER_METHODS])
    def test_restricted_empty_members_matches_nothing(self, method: str) -> None:
        """Return an empty-member filter for an empty restricted scope."""

        access = RefDataAccess(user_id=None, is_full_access=False)
        result = getattr(access, method)("field")
        assert isinstance(result, UuidSetFilter)
        assert result.members == frozenset()

    def test_each_method_uses_its_own_member_set(self) -> None:
        """Keep each filter helper bound to its matching member set."""

        values = {attr: {uuid4()} for _, attr in REF_FILTER_METHODS}
        access = RefDataAccess(user_id=None, is_full_access=False, **values)
        for method, attr in REF_FILTER_METHODS:
            assert getattr(access, method)("f").members == values[attr]


class TestSimilarCase:
    """Validate SimilarCase required fields and values."""

    def test_valid(self) -> None:
        """Accept a SimilarCase with an ID and timestamp."""

        case_id = uuid4()
        similar = SimilarCase(id=case_id, timed_at=NOW)
        assert similar.id == case_id
        assert similar.timed_at == NOW

    @pytest.mark.parametrize(
        "kwargs",
        [
            pytest.param({"id": uuid4()}, id="missing-timed-at"),
            pytest.param({"timed_at": NOW}, id="missing-id"),
            pytest.param({"id": uuid4(), "timed_at": None}, id="none-timed-at"),
            pytest.param({"id": "not-a-uuid", "timed_at": NOW}, id="bad-id"),
        ],
    )
    def test_invalid(self, kwargs: dict) -> None:
        """Reject missing or invalid SimilarCase fields."""

        with pytest.raises(ValidationError):
            SimilarCase(**kwargs)


class TestCaseSeqDistance:
    """Validate CaseSeqDistance serialization and input constraints."""

    def test_empty_distances(self) -> None:
        """Accept a CaseSeqDistance with an empty distance mapping."""

        case_id = uuid4()

        result = CaseSeqDistance(id=case_id, distances={})

        assert result.id == case_id
        assert result.distances == {}

    def test_uuid_distance_keys_round_trip_through_json(self) -> None:
        """Serialize UUID distance keys as strings and restore them."""

        case_id = uuid4()
        target_case_id = uuid4()
        profile_id = uuid4()
        result = CaseSeqDistance(
            id=case_id, seq_profile_id=profile_id, distances={target_case_id: 1.25}
        )

        serialized = result.model_dump(mode="json")

        assert serialized == {
            "id": str(case_id),
            "distances": {str(target_case_id): 1.25},
            "created_at": None,
            "modified_at": None,
            "modified_by": None,
            "seq_profile_id": str(profile_id),
            "is_qc_excluded": False,
        }
        assert CaseSeqDistance.model_validate(serialized) == result

    @pytest.mark.parametrize(
        "kwargs",
        [
            pytest.param({"distances": {}}, id="missing-id"),
            pytest.param({"id": uuid4()}, id="missing-distances"),
            pytest.param(
                {"id": uuid4(), "distances": {"not-a-uuid": 1.0}},
                id="invalid-target-id",
            ),
            pytest.param(
                {"id": uuid4(), "distances": {uuid4(): "not-a-distance"}},
                id="invalid-distance",
            ),
        ],
    )
    def test_invalid(self, kwargs: dict) -> None:
        """Reject missing or invalid CaseSeqDistance fields."""

        with pytest.raises(ValidationError):
            CaseSeqDistance(**kwargs)
