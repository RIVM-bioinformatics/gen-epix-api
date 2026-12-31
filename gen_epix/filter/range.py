"""Generic filters for bounded scalar ranges."""

from typing import Any, Literal, Self

from pydantic import Field, model_validator

from gen_epix.filter.base import Filter
from gen_epix.filter.enum import ComparisonOperator, FilterType


class RangeFilter(Filter):
    """Represents a filter matching values with configurable boundary operators.

    Model validation:
    At least one bound is required; ordered bounds and compatible censor
    operators are enforced before building the matching function.
    """

    type: Literal[FilterType.RANGE.value] = FilterType.RANGE.value  # type: ignore[name-defined]

    lower_bound: Any | None = Field(
        default=None, description="The lower bound of the range.", frozen=True
    )
    lower_bound_censor: ComparisonOperator = Field(
        default=ComparisonOperator.GTE,
        description="The censor of the lower bound.",
        frozen=True,
    )
    upper_bound: Any | None = Field(
        default=None, description="The upper bound of the range.", frozen=True
    )
    upper_bound_censor: ComparisonOperator = Field(
        default=ComparisonOperator.ST,
        description="The censor of the upper bound.",
        frozen=True,
    )

    def _validate_state_bounds(self) -> None:
        """Validate bound presence, ordering, and compatible censor operators.

        Raises:
            AssertionError: If bounds or censor operators form an invalid range.
        """
        # Validate the bounds and censors
        if self.lower_bound is None and self.upper_bound is None:
            raise AssertionError("At least one bound must be set.")
        if self.lower_bound is not None and self.upper_bound is not None:
            if self.lower_bound > self.upper_bound:
                raise AssertionError(
                    f"Lower bound ({self.lower_bound}) must be less than or equal"
                    " to upper bound ({self.upper_bound})."
                )
            if self.lower_bound == self.upper_bound:
                self._validate_equal_bound_censors()
        self._validate_bound_censors()

    def _validate_equal_bound_censors(self) -> None:
        """Require an equal lower and upper bound to be inclusive."""
        if (
            self.lower_bound_censor != ComparisonOperator.GTE
            or self.upper_bound_censor != ComparisonOperator.STE
        ):
            raise AssertionError(
                f"Lower bound censor ({self.lower_bound_censor}) must be >="
                " and upper bound censor ({self.upper_bound_censor}) must be"
                " <= in case both bounds are equal."
            )

    def _validate_bound_censors(self) -> None:
        """Validate that lower and upper censors point into the range."""
        if self.lower_bound_censor is not None and self.lower_bound_censor not in {
            ComparisonOperator.GT,
            ComparisonOperator.GTE,
        }:
            raise AssertionError("Lower bound censor must be > or >=.")
        if self.upper_bound_censor is not None and self.upper_bound_censor not in {
            ComparisonOperator.ST,
            ComparisonOperator.STE,
        }:
            raise AssertionError("Upper bound censor must be < or <=.")

    @model_validator(mode="after")
    def _validate_state(self) -> Self:
        """Validate bounds and build the optimized range matching function."""
        self._validate_state_bounds()
        # Generate the function to check if a value is within the range
        # The function is generated instead of defined to be able to optimize the check
        if self.lower_bound is not None and self.upper_bound is not None:
            self._build_bounded_matcher()
        elif self.lower_bound is not None:
            self._build_lower_bound_matcher()
        elif self.upper_bound is not None:
            self._build_upper_bound_matcher()
        return self

    def _build_bounded_matcher(self) -> None:
        """Build a matcher for a range with both bounds configured."""
        if self.lower_bound == self.upper_bound:
            self._match = lambda x: x == self.lower_bound  # type: ignore
        elif (
            self.lower_bound_censor == ComparisonOperator.GTE
            and self.upper_bound_censor == ComparisonOperator.ST
        ):
            self._match = (  # type: ignore
                lambda x: self.lower_bound <= x < self.upper_bound  # type: ignore
            )
        elif (
            self.lower_bound_censor == ComparisonOperator.GTE
            and self.upper_bound_censor == ComparisonOperator.STE
        ):
            self._match = (  # type: ignore
                lambda x: self.lower_bound <= x <= self.upper_bound  # type: ignore
            )
        elif (
            self.lower_bound_censor == ComparisonOperator.GT
            and self.upper_bound_censor == ComparisonOperator.ST
        ):
            self._match = (  # type: ignore
                lambda x: self.lower_bound < x < self.upper_bound  # type: ignore
            )
        elif (
            self.lower_bound_censor == ComparisonOperator.GT
            and self.upper_bound_censor == ComparisonOperator.STE
        ):
            self._match = (  # type: ignore
                lambda x: self.lower_bound < x <= self.upper_bound  # type: ignore
            )

    def _build_lower_bound_matcher(self) -> None:
        """Build a matcher for a lower-bounded range."""
        if self.lower_bound_censor == ComparisonOperator.GTE:
            self._match = lambda x: self.lower_bound <= x  # type: ignore
        else:
            self._match = lambda x: self.lower_bound < x  # type: ignore

    def _build_upper_bound_matcher(self) -> None:
        """Build a matcher for an upper-bounded range."""
        if self.upper_bound_censor == ComparisonOperator.ST:
            self._match = lambda x: x < self.upper_bound  # type: ignore
        else:
            self._match = lambda x: x <= self.upper_bound  # type: ignore

    def _match(self, value: Any) -> bool:
        """Match a value against the configured bounds.

        Args:
            value: The scalar value to match.

        Returns:
            Whether the value is within the configured range.
        """
        if self.lower_bound is not None:
            if (
                self.lower_bound_censor == ComparisonOperator.GTE
                and value < self.lower_bound
            ):
                return False
            if (
                self.lower_bound_censor == ComparisonOperator.GT
                and value <= self.lower_bound
            ):
                return False
        if self.upper_bound is not None:
            if (
                self.upper_bound_censor == ComparisonOperator.ST
                and value >= self.upper_bound
            ):
                return False
            if (
                self.upper_bound_censor == ComparisonOperator.STE
                and value > self.upper_bound
            ):
                return False
        return True
