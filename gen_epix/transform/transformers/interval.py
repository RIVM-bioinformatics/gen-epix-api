"""Transform numeric values and interval labels between categorizations."""

import math
from collections.abc import Hashable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, NoReturn, TypedDict

from gen_epix.fastapp.enum import OnException
from gen_epix.transform.adapter import ObjectAdapter
from gen_epix.transform.enum import IntervalTransformStrategy
from gen_epix.transform.transformer import Transformer


# TODO: make this a regular class and add methods like __in__ that take another interval, a number or None; __eq__, __lt__, __gt__, __le__, __ge__, __str__, __repr__ etc., moving this logic from the two tranformer classes here
class IntervalDict(TypedDict):
    """Encapsulates normalized interval bounds and endpoint metadata."""

    name: Hashable
    lb: float
    ub: float
    lb_in: bool
    ub_in: bool


@dataclass
class _Interval:
    """Store an interval's label, bounds, and endpoint inclusivity."""

    name: Hashable
    lower_bound: float | int | Decimal
    upper_bound: float | int | Decimal
    lower_bound_is_inclusive: bool
    upper_bound_is_inclusive: bool


class IntervalTransformer(Transformer):
    """Encapsulates mapping a numeric field to its configured interval.

    Bounds may be open or closed and `None` represents an unbounded endpoint.
    """

    def __init__(
        self,
        src_field: Hashable,
        interval_names: list[Hashable],
        lower_bounds: list[float | int | Decimal | None],
        upper_bounds: list[float | int | Decimal | None],
        tgt_field: Hashable | None = None,
        lower_bound_is_inclusive: list[bool] | bool = True,
        upper_bound_is_inclusive: list[bool] | bool = False,
        name: str | None = None,
        # TODO: split on_no_match into on_invalid_source (default SET_NO_RETURN) and on_no_target (default SET_NONE); do this for all transformers
        on_no_match: Literal[
            OnException.RAISE, OnException.SET_NONE, OnException.SET_NO_RETURN
        ] = OnException.RAISE,
    ) -> None:
        """
        Build a numeric-to-interval mapping and validate interval boundaries.

        Args:
            src_field: Field read from each row-like object.
            interval_names: Values written when the source value falls in an interval.
            lower_bounds: Lower interval bounds; None represents negative infinity.
            upper_bounds: Upper interval bounds; None represents positive infinity.
            tgt_field: Field to write; defaults to the source field.
            lower_bound_is_inclusive: Inclusivity for lower interval bounds.
            upper_bound_is_inclusive: Inclusivity for upper interval bounds.
            name: Optional transformer name used in result metadata.
            on_no_match: Behavior when a source value cannot be mapped.

        Raises:
            ValueError: Raised when on_no_match is unsupported, a lower bound is
                greater than its upper bound, or intervals overlap.
        """
        if on_no_match not in (
            OnException.RAISE,
            OnException.SET_NONE,
            OnException.SET_NO_RETURN,
        ):
            raise ValueError(f"Invalid on_no_match value {on_no_match}")

        # Initialise some
        super().__init__(name)
        self.src_field = src_field
        self.tgt_field = tgt_field or src_field
        self._on_no_match = on_no_match
        if isinstance(lower_bound_is_inclusive, list):
            lower_inclusivity = list(lower_bound_is_inclusive)
        else:
            lower_inclusivity = [lower_bound_is_inclusive] * len(lower_bounds)
        if isinstance(upper_bound_is_inclusive, list):
            upper_inclusivity = list(upper_bound_is_inclusive)
        else:
            upper_inclusivity = [upper_bound_is_inclusive] * len(lower_bounds)
        self._intervals = []
        for index, lower_bound in enumerate(lower_bounds):
            upper_bound = upper_bounds[index]
            self._intervals.append(
                _Interval(
                    name=interval_names[index],
                    lower_bound=(-math.inf if lower_bound is None else lower_bound),
                    upper_bound=(math.inf if upper_bound is None else upper_bound),
                    lower_bound_is_inclusive=lower_inclusivity[index],
                    upper_bound_is_inclusive=upper_inclusivity[index],
                )
            )
        self._intervals.sort(key=lambda interval: interval.lower_bound)
        self._validate_intervals()

    @property
    def _interval_names(self) -> list[Hashable]:
        """Return interval labels in lower-bound order."""
        return [interval.name for interval in self._intervals]

    @property
    def _lower_bounds(self) -> list[float | int | Decimal]:
        """Return lower bounds in interval order."""
        return [interval.lower_bound for interval in self._intervals]

    @property
    def _upper_bounds(self) -> list[float | int | Decimal]:
        """Return upper bounds in interval order."""
        return [interval.upper_bound for interval in self._intervals]

    @property
    def _lower_bound_is_inclusive(self) -> list[bool]:
        """Return lower-bound inclusivity in interval order."""
        return [interval.lower_bound_is_inclusive for interval in self._intervals]

    @property
    def _upper_bound_is_inclusive(self) -> list[bool]:
        """Return upper-bound inclusivity in interval order."""
        return [interval.upper_bound_is_inclusive for interval in self._intervals]

    def _validate_intervals(self) -> None:
        """Ensure each interval is ordered and no adjacent intervals overlap."""
        # Verify input
        for interval in self._intervals:
            if interval.lower_bound > interval.upper_bound:
                raise ValueError(
                    f"Lower bound {interval.lower_bound} must be less than "
                    f"upper bound {interval.upper_bound}"
                )
        for first, second in zip(self._intervals, self._intervals[1:]):
            if second.lower_bound < first.upper_bound or (
                second.lower_bound == first.upper_bound
                and second.lower_bound_is_inclusive
                and first.upper_bound_is_inclusive
            ):
                raise ValueError(
                    "Intervals overlap: "
                    f"{self._format_interval(first)} and "
                    f"{self._format_interval(second)}"
                )

    @staticmethod
    def _format_interval(interval: _Interval) -> str:
        """Return an interval as a bracketed pair of bounds."""
        lower_bracket = "[" if interval.lower_bound_is_inclusive else "]"
        upper_bracket = "]" if interval.upper_bound_is_inclusive else "["
        return (
            f"{lower_bracket}{interval.lower_bound},"
            f"{interval.upper_bound}{upper_bracket}"
        )

    def _map_to_interval(
        self,
        value: Any,
        on_no_match: Literal[
            OnException.RAISE, OnException.SET_NONE, OnException.SET_NO_RETURN
        ],
    ) -> Hashable | None | NoReturn:
        """
        Map a single numeric value according to the configured intervals.

        Args:
            value: Source value to place into an interval.
            on_no_match: Behavior when the value is not numeric or has no interval.

        Returns:
            The matching interval name, None, or NoReturn according to the configured
            no-match behavior.

        Raises:
            ValueError: Raised when no interval matches and on_no_match is RAISE.
            NotImplementedError: Raised for unsupported no-match behavior.
        """
        if value is None:
            return None
        if not isinstance(value, (int, float, Decimal)):
            return self._handle_no_interval_match(value, on_no_match)
        for interval in self._intervals:
            # Match interval
            match_lb = value > interval.lower_bound or (
                value == interval.lower_bound and interval.lower_bound_is_inclusive
            )
            match_ub = value < interval.upper_bound or (
                value == interval.upper_bound and interval.upper_bound_is_inclusive
            )
            if match_lb and match_ub:
                # Interval matches -> assign value to target field and stop
                return interval.name
        # Does not match to any interval
        return self._handle_no_interval_match(value, on_no_match)

    @staticmethod
    def _handle_no_interval_match(
        value: Any,
        on_no_match: OnException,
    ) -> Hashable | None | NoReturn:
        """Apply the configured behavior when a value has no interval match."""
        if on_no_match == OnException.RAISE:
            raise ValueError(f"Value {value} does not match any interval")
        if on_no_match == OnException.SET_NONE:
            return None
        if on_no_match == OnException.SET_NO_RETURN:
            return NoReturn
        raise NotImplementedError(f"Invalid on_no_match value {on_no_match}")

    def transform(self, obj: ObjectAdapter) -> ObjectAdapter:
        """Map the source field and write the interval name to the target field."""
        src_value = obj.get(self.src_field)
        tgt_value = self.transform_value(src_value)
        obj.set(self.tgt_field, tgt_value)
        return obj

    def transform_value(self, value: Any) -> Hashable | None | NoReturn:
        """Return the interval name selected for `value` under no-match policy."""
        tgt_value = self._map_to_interval(value, self._on_no_match)
        return tgt_value

    def is_transformable(self, value: Any) -> bool:
        """Return whether `value` matches an interval without mutating an object."""
        if value is None:
            return True  # None values are always transformable

        tgt_value = self._map_to_interval(value, OnException.SET_NO_RETURN)
        return tgt_value != NoReturn


class IntervalToIntervalTransformer(Transformer):
    """Encapsulates mapping interval labels between categorizations.

    Source intervals are mapped to contained target intervals, or to the target
    with the largest overlap when that strategy is configured.
    """

    def __init__(
        self,
        src_field: Hashable,
        src_interval_names: list[Hashable],
        src_lower_bounds: list[float | int | Decimal | None],
        src_upper_bounds: list[float | int | Decimal | None],
        tgt_interval_names: list[Hashable],
        tgt_lower_bounds: list[float | int | Decimal | None],
        tgt_upper_bounds: list[float | int | Decimal | None],
        tgt_field: Hashable | None = None,
        src_lower_bound_is_inclusive: list[bool] | bool = True,
        src_upper_bound_is_inclusive: list[bool] | bool = False,
        tgt_lower_bound_is_inclusive: list[bool] | bool = True,
        tgt_upper_bound_is_inclusive: list[bool] | bool = False,
        name: str | None = None,
        on_no_match: Literal[
            OnException.RAISE, OnException.SET_NONE, OnException.SET_NO_RETURN
        ] = OnException.RAISE,
        transform_strategy: IntervalTransformStrategy = IntervalTransformStrategy.CONTAINS_ONLY,
    ) -> None:
        """
        Build an interval-to-interval mapping between two categorizations.

        Args:
            src_field: Field containing the source interval name.
            src_interval_names: Source categorization interval names.
            src_lower_bounds: Source lower bounds; None represents negative infinity.
            src_upper_bounds: Source upper bounds; None represents positive infinity.
            tgt_interval_names: Target categorization interval names.
            tgt_lower_bounds: Target lower bounds; None represents negative infinity.
            tgt_upper_bounds: Target upper bounds; None represents positive infinity.
            tgt_field: Field to write; defaults to the source field.
            src_lower_bound_is_inclusive: Inclusivity for source lower bounds.
            src_upper_bound_is_inclusive: Inclusivity for source upper bounds.
            tgt_lower_bound_is_inclusive: Inclusivity for target lower bounds.
            tgt_upper_bound_is_inclusive: Inclusivity for target upper bounds.
            name: Optional transformer name used in result metadata.
            on_no_match: Behavior when a source interval cannot be mapped.
            transform_strategy: Mapping strategy used when containment is not enough.

        Raises:
            ValueError: Raised when on_no_match is unsupported.
        """
        if on_no_match not in (
            OnException.RAISE,
            OnException.SET_NONE,
            OnException.SET_NO_RETURN,
        ):
            raise ValueError(f"Invalid on_no_match value {on_no_match}")

        super().__init__(name)
        self.src_field = src_field
        self.tgt_field = tgt_field or src_field
        self._transform_strategy = transform_strategy
        self._on_no_match = on_no_match

        # Initialize source intervals
        self._src_intervals = self._create_interval_list(
            src_interval_names,
            src_lower_bounds,
            src_upper_bounds,
            src_lower_bound_is_inclusive,
            src_upper_bound_is_inclusive,
        )

        # Initialize target intervals
        self._tgt_intervals = self._create_interval_list(
            tgt_interval_names,
            tgt_lower_bounds,
            tgt_upper_bounds,
            tgt_lower_bound_is_inclusive,
            tgt_upper_bound_is_inclusive,
        )

        # Pre-compute mapping from source to target intervals
        self._interval_mapping = self._compute_interval_mapping()

    def _create_interval_list(
        self,
        names: list[Hashable],
        lower_bounds: list[float | int | Decimal | None],
        upper_bounds: list[float | int | Decimal | None],
        lower_inclusive: list[bool] | bool,
        upper_inclusive: list[bool] | bool,
    ) -> list[IntervalDict]:
        """Normalize parallel bound and inclusivity lists into interval records."""
        n_intervals = len(names)

        if isinstance(lower_inclusive, bool):
            lower_inclusive = [lower_inclusive] * n_intervals
        if isinstance(upper_inclusive, bool):
            upper_inclusive = [upper_inclusive] * n_intervals

        intervals = []
        for i in range(n_intervals):
            intervals.append(
                IntervalDict(
                    name=names[i],
                    lb=(
                        -math.inf
                        if lower_bounds[i] is None
                        else float(lower_bounds[i] or 0)
                    ),
                    ub=(
                        math.inf
                        if upper_bounds[i] is None
                        else float(upper_bounds[i] or 0)
                    ),
                    lb_in=lower_inclusive[i],
                    ub_in=upper_inclusive[i],
                )
            )

        return intervals

    def _compute_interval_mapping(self) -> dict[Hashable, Hashable]:
        """Build the source-to-target mapping for the configured strategy.

        Source intervals map to a containing target interval when available. The
        largest-overlap strategy maps otherwise unmatched source intervals to the
        target interval with the greatest positive overlap.

        Returns:
            Mapping from source interval names to target interval names.

        Raises:
            NotImplementedError: If the configured transform strategy is unsupported.
        """
        mapping = {}

        for src_interval in self._src_intervals:
            target_interval = self._find_target_interval(src_interval)
            if target_interval is not None:
                mapping[src_interval["name"]] = target_interval["name"]

        return mapping

    def _find_target_interval(self, src_interval: IntervalDict) -> IntervalDict | None:
        """Find the containing target interval or the best positive overlap."""
        best_match = None
        max_overlap: float = 0.0

        for tgt_interval in self._tgt_intervals:
            overlap = self._calculate_overlap(src_interval, tgt_interval)
            if self._is_contained(src_interval, tgt_interval):
                return tgt_interval
            if self._transform_strategy == IntervalTransformStrategy.CONTAINS_ONLY:
                continue  # Skip if source interval is not contained in target

            if self._transform_strategy == IntervalTransformStrategy.LARGEST_OVERLAP:
                # Map to target with largest overlap
                if overlap > max_overlap:
                    max_overlap = overlap
                    best_match = tgt_interval
                continue
            raise NotImplementedError(
                f"transform_strategy={self._transform_strategy} not implemented"
            )

        if (
            self._transform_strategy == IntervalTransformStrategy.LARGEST_OVERLAP
            and best_match is not None
            and max_overlap > 0
        ):
            return best_match
        return None

    def _calculate_overlap(
        self,
        src_interval: IntervalDict,
        tgt_interval: IntervalDict,
    ) -> float:
        """Return the numeric length shared by two normalized intervals."""
        # Determine effective bounds for overlap calculation
        overlap_start = max(src_interval["lb"], tgt_interval["lb"])
        overlap_end = min(src_interval["ub"], tgt_interval["ub"])

        if overlap_start >= overlap_end:
            return 0.0

        # Handle infinite bounds
        if math.isinf(overlap_start) or math.isinf(overlap_end):
            return float("inf")

        return overlap_end - overlap_start

    def _is_contained(
        self, src_interval: IntervalDict, tgt_interval: IntervalDict
    ) -> bool:
        """Return whether the source interval, including endpoint rules, fits in target."""
        # Check lower bound
        if src_interval["lb"] < tgt_interval["lb"]:
            return False
        if (
            src_interval["lb"] == tgt_interval["lb"]
            and src_interval["lb_in"]
            and not tgt_interval["lb_in"]
        ):
            return False

        # Check upper bound
        if src_interval["ub"] > tgt_interval["ub"]:
            return False
        if (
            src_interval["ub"] == tgt_interval["ub"]
            and src_interval["ub_in"]
            and not tgt_interval["ub_in"]
        ):
            return False

        return True

    def _map_interval(self, src_interval_name: Hashable) -> Hashable | None | NoReturn:
        """Resolve a source interval name using the precomputed mapping.

        Missing mappings follow the configured ``on_no_match`` behavior: raise an
        error, return ``None``, or return the ``NoReturn`` sentinel.

        Args:
            src_interval_name: Source interval label to transform.

        Returns:
            Target interval label, ``None``, or the ``NoReturn`` sentinel.

        Raises:
            ValueError: If no mapping exists and ``on_no_match`` is ``RAISE``.
            NotImplementedError: If ``on_no_match`` is unsupported.
        """
        if src_interval_name is None:
            return None

        mapped_name = self._interval_mapping.get(src_interval_name)
        if mapped_name is None:
            if self._on_no_match == OnException.RAISE:
                raise ValueError(
                    f"Source interval '{src_interval_name}' does not exist in the mapping."
                )
            if self._on_no_match == OnException.SET_NONE:
                return None
            if self._on_no_match == OnException.SET_NO_RETURN:
                return NoReturn
            raise NotImplementedError(
                f"on_no_match={self._on_no_match} not implemented"
            )
        return mapped_name

    def transform(self, obj: ObjectAdapter) -> ObjectAdapter:
        """Map the source interval field and write the result to the target field."""
        src_value = obj.get(self.src_field)
        tgt_value = self.transform_value(src_value)
        obj.set(self.tgt_field, tgt_value)
        return obj

    def transform_value(self, src_interval_name: Hashable) -> Hashable | None:
        """Map an interval label directly without adapting or mutating an object."""
        tgt_value = self._map_interval(src_interval_name)
        return tgt_value

    def is_transformable(self, src_interval_name: Hashable) -> bool:
        """Return whether a source label has a configured target mapping."""
        if src_interval_name is None:
            return True

        return src_interval_name in self._interval_mapping
