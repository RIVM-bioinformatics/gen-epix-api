"""Regular-expression filter models."""

import re
from typing import Any, Literal, Self

from pydantic import Field, PrivateAttr, model_validator

from gen_epix.filter.base import Filter
from gen_epix.filter.enum import FilterType


class RegexFilter(Filter):
    """Represents a filter matching values with a regular expression.

    Model validation:
    The configured pattern must compile as a Python regular expression.
    """

    type: Literal[FilterType.REGEX.value] = FilterType.REGEX.value  # type: ignore[name-defined]

    pattern: str = Field(description="The regular expression to match.", frozen=True)
    _pattern: re.Pattern[str] = PrivateAttr()

    @model_validator(mode="after")
    def _validate_state(self) -> Self:
        """Compile the configured regular-expression pattern."""
        try:
            self._pattern = re.compile(self.pattern)
        except re.error as exc:
            raise AssertionError("Invalid regular expression.") from exc
        return self

    def _match(self, value: Any) -> bool:
        """Return whether a value matches the compiled regular expression."""
        return self._pattern.match(value) is not None
