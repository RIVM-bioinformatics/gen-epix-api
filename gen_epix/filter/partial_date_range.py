"""Range filters for dates represented at partial ISO precision."""

import datetime
from collections.abc import Callable
from typing import Literal, Self

import dateutil
from pydantic import Field, PrivateAttr, model_validator

from gen_epix.filter import enum
from gen_epix.filter.enum import FilterType
from gen_epix.filter.range import RangeFilter


class PartialDateRangeFilter(RangeFilter):
    """Represents a filter matching partial dates within a configured range.

    Model validation:
    Bound strings are expanded to their represented intervals before matching.
    """

    type: Literal[FilterType.PARTIAL_DATE_RANGE.value] = (  # type: ignore[name-defined]
        FilterType.PARTIAL_DATE_RANGE.value
    )

    lower_bound: str | None = Field(
        default=None, description="The lower bound of the range.", frozen=True
    )
    upper_bound: str | None = Field(
        default=None, description="The upper bound of the range.", frozen=True
    )

    _llb: datetime.datetime | None = PrivateAttr(default=None)
    _ulb: datetime.datetime | None = PrivateAttr(default=None)
    _lub: datetime.datetime | None = PrivateAttr(default=None)
    _uub: datetime.datetime | None = PrivateAttr(default=None)

    @staticmethod
    def fromisoformat(datetime_str: str) -> datetime.datetime:
        """Parse an ISO-formatted datetime string."""
        return datetime.datetime.fromisoformat(datetime_str)

    @staticmethod
    def _get_datetime_bounds(value: str) -> tuple[datetime.datetime, datetime.datetime]:
        """Return the inclusive lower and exclusive upper datetime bounds."""
        fromisoformat = PartialDateRangeFilter.fromisoformat
        duration: datetime.timedelta | dateutil.relativedelta.relativedelta
        if len(value) == 4:
            start = fromisoformat(f"{value}-01-01")
            duration = dateutil.relativedelta.relativedelta(years=1)
        elif len(value) == 7:
            if "Q" in value:
                quarter_month = {
                    "1": "01",
                    "2": "04",
                    "3": "07",
                    "4": "10",
                }.get(value[-1])
                if quarter_month is None:
                    raise ValueError(f"Invalid partial-date quarter: {value}")
                start = fromisoformat(f"{value[:4]}-{quarter_month}-01")
                duration = dateutil.relativedelta.relativedelta(months=3)
            else:
                start = fromisoformat(f"{value}-01")
                duration = dateutil.relativedelta.relativedelta(months=1)
        elif len(value) == 8:
            start = fromisoformat(value)
            duration = (
                datetime.timedelta(weeks=1)
                if "W" in value
                else datetime.timedelta(days=1)
            )
        else:
            start = fromisoformat(value)
            duration = {
                10: datetime.timedelta(days=1),
                13: datetime.timedelta(hours=1),
                16: datetime.timedelta(minutes=1),
                19: datetime.timedelta(seconds=1),
            }.get(len(value), datetime.timedelta(seconds=1))
        return start, start + duration

    @model_validator(mode="after")
    def _validate_partial_date_state(self) -> Self:
        """Derive bound intervals and build the partial-date matching function."""
        self._derive_bound_intervals()
        self._match = self._build_matcher()  # type: ignore
        return self

    def _derive_bound_intervals(self) -> None:
        """Derive inclusive and exclusive intervals for configured bounds."""
        # Derive lower/upper lower bound and lower/upper upper bound from string bounds
        lower_bounds: tuple[datetime.datetime | None, datetime.datetime | None] = (
            self._get_datetime_bounds(self.lower_bound)
            if self.lower_bound is not None
            else (None, None)
        )
        self._llb, self._ulb = lower_bounds
        upper_bounds: tuple[datetime.datetime | None, datetime.datetime | None] = (
            self._get_datetime_bounds(self.upper_bound)
            if self.upper_bound is not None
            else (None, None)
        )
        self._lub, self._uub = upper_bounds

    def _build_matcher(self) -> Callable[[str], bool]:
        # Generate the function to check if a value is within the range
        # The function is generated instead of defined to be able to optimize the check
        if self.lower_bound is not None and self.upper_bound is not None:
            return self._build_partial_bounded_matcher()
        if self.lower_bound is not None:
            return self._build_partial_lower_bound_matcher()
        if self.upper_bound is not None:
            return self._build_partial_upper_bound_matcher()
        raise AssertionError("At least one bound must be set.")

    def _build_partial_bounded_matcher(self) -> Callable[[str], bool]:
        """Build a matcher for a partial-date range with both bounds."""
        lower_start, lower_end = self._llb, self._ulb
        upper_start, upper_end = self._lub, self._uub
        assert (
            lower_start is not None
            and lower_end is not None
            and upper_start is not None
            and upper_end is not None
        )
        if (
            self.lower_bound_censor == enum.ComparisonOperator.GTE
            and self.upper_bound_censor == enum.ComparisonOperator.ST
        ):

            def _match(value: str) -> bool:
                """Match a partial date with inclusive lower and exclusive upper bounds."""
                l_value, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_start <= l_value and u_value <= upper_start

        elif (
            self.lower_bound_censor == enum.ComparisonOperator.GTE
            and self.upper_bound_censor == enum.ComparisonOperator.STE
        ):

            def _match(value: str) -> bool:
                """Match a partial date with inclusive range bounds."""
                l_value, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_start <= l_value and u_value <= upper_end

        elif (
            self.lower_bound_censor == enum.ComparisonOperator.GT
            and self.upper_bound_censor == enum.ComparisonOperator.ST
        ):

            def _match(value: str) -> bool:
                """Match a partial date with exclusive lower and upper bounds."""
                l_value, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_end <= l_value and u_value <= upper_start

        else:

            def _match(value: str) -> bool:
                """Match a partial date with exclusive lower and inclusive upper bounds."""
                l_value, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_end <= l_value and u_value <= upper_end

        return _match

    def _build_partial_lower_bound_matcher(self) -> Callable[[str], bool]:
        """Build a matcher for a partial-date lower bound."""
        lower_start, lower_end = self._llb, self._ulb
        assert lower_start is not None and lower_end is not None
        if self.lower_bound_censor == enum.ComparisonOperator.GTE:

            def _match(value: str) -> bool:
                """Match a partial date against an inclusive lower bound."""
                l_value, _ = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_start <= l_value

        else:

            def _match(value: str) -> bool:
                """Match a partial date against an exclusive lower bound."""
                l_value, _ = PartialDateRangeFilter._get_datetime_bounds(value)
                return lower_end <= l_value

        return _match

    def _build_partial_upper_bound_matcher(self) -> Callable[[str], bool]:
        """Build a matcher for a partial-date upper bound."""
        upper_start, upper_end = self._lub, self._uub
        assert upper_start is not None and upper_end is not None
        if self.upper_bound_censor == enum.ComparisonOperator.ST:

            def _match(value: str) -> bool:
                """Match a partial date against an exclusive upper bound."""
                _, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return u_value <= upper_start

        else:

            def _match(value: str) -> bool:
                """Match a partial date against an inclusive upper bound."""
                _, u_value = PartialDateRangeFilter._get_datetime_bounds(value)
                return u_value <= upper_end

        return _match
