"""Adapters that expose a common field interface for row-like objects.

The adapters let transformers read, update, and inspect dictionaries, Pydantic
models, and Polars-like objects without depending on one concrete representation.
"""

import importlib
from collections.abc import Hashable, Iterator
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel


@runtime_checkable
class RowLike(Protocol):
    # Pylint flags structural protocol stubs duplicated by separate interfaces.
    # pylint: disable=duplicate-code
    """Encapsulates the structural interface for row-oriented transformations."""

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Return the value for a key, or a fallback when it is absent.

        Args:
            key: Field name or other hashable field identifier.
            default: Value returned when the key is absent.

        Returns:
            Stored value for ``key``, or ``default``.

        Raises:
            NotImplementedError: Always, until a compatible row type implements it.
        """
        raise NotImplementedError()

    def __getitem__(self, key: Hashable) -> Any:
        """Return the value associated with a required key.

        Args:
            key: Field name or other hashable field identifier.

        Returns:
            Stored value for ``key``.

        Raises:
            NotImplementedError: Always, until a compatible row type implements it.
        """
        raise NotImplementedError()

    def __setitem__(self, key: Hashable, value: Any) -> None:
        """Set the value associated with a key.

        Args:
            key: Field name or other hashable field identifier.
            value: Value to store for ``key``.

        Raises:
            NotImplementedError: Always, until a compatible row type implements it.
        """
        raise NotImplementedError()

    def __contains__(self, key: Hashable) -> bool:
        """Return whether a key is present.

        Args:
            key: Field name or other hashable field identifier.

        Returns:
            Whether ``key`` is present.

        Raises:
            NotImplementedError: Always, until a compatible row type implements it.
        """
        raise NotImplementedError()

    def keys(self) -> Iterator[Hashable]:
        """Iterate over available keys.

        Yields:
            Field name or other hashable field identifier.

        Returns:
            An iterator over available field identifiers.

        Raises:
            NotImplementedError: Always, until a compatible row type implements it.
        """
        raise NotImplementedError()


class DictAdapter:
    """Encapsulates adapting a mutable dictionary to the field interface."""

    def __init__(self, obj: dict):
        """Wrap a mutable mapping so transformers can read and update it."""
        self._obj = obj

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Get value by key with optional default."""
        return self._obj.get(key, default)

    def set(self, key: Hashable, value: Any) -> None:
        """Set value by key."""
        self._obj[key] = value

    def has_key(self, key: Hashable) -> bool:
        """Check if key exists."""
        return key in self._obj

    def keys(self) -> Iterator[Hashable]:
        """Get all keys."""
        return iter(self._obj.keys())

    def unwrap(self) -> dict:
        """Return the wrapped dictionary."""
        return self._obj


class PydanticAdapter:
    """Encapsulates adapting a Pydantic model to the field interface."""

    def __init__(self, obj: BaseModel):
        """Wrap a Pydantic model and expose fields through adapter methods."""
        self._obj = obj

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Get value by key with optional default."""
        return getattr(self._obj, str(key), default)

    def set(self, key: Hashable, value: Any) -> None:
        """Set value by key."""
        setattr(self._obj, str(key), value)

    def has_key(self, key: Hashable) -> bool:
        """Check if key exists."""
        return hasattr(self._obj, str(key))

    def keys(self) -> Iterator[Hashable]:
        """Get all keys."""
        return iter(self._obj.model_fields.keys())

    def unwrap(self) -> BaseModel:
        """Return the wrapped Pydantic model."""
        return self._obj


class PolarsAdapter:
    """Encapsulates adapting a Polars-like object to the field interface."""

    def __init__(self, obj: Any):
        """Wrap a Polars-like object that exposes column access."""
        self._obj = obj

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Get value by key with optional default."""
        try:
            return self._obj[key]
        except (KeyError, IndexError):
            return default

    def set(self, key: Hashable, value: Any) -> None:
        """Set value by key."""
        polars = importlib.import_module("polars")
        self._obj = self._obj.with_columns(polars.Series(str(key), value))

    def has_key(self, key: Hashable) -> bool:
        """Check if key exists."""
        return str(key) in self._obj.columns

    def keys(self) -> Iterator[Hashable]:
        """Get all keys."""
        return iter(self._obj.columns)

    def unwrap(self) -> Any:
        """Return the wrapped dataframe, including any adapter-applied updates."""
        return self._obj


class ObjectAdapter:
    """Encapsulates adapter selection for supported object representations.

    Supported values are dictionaries, Pydantic models, and objects exposing a
    Polars-style `columns` attribute or dataframe protocol.

    Raises:
        ValueError: If `obj` does not match a supported representation.
    """

    def __init__(self, obj: dict | BaseModel | Any):
        """Select the concrete adapter for the wrapped object."""
        self._adapter = self._create_adapter(obj)

    def _create_adapter(
        self, obj: Any
    ) -> DictAdapter | PydanticAdapter | PolarsAdapter:
        """Select the concrete adapter appropriate for an object representation.

        Dictionaries retain in-place updates, Pydantic models expose model fields,
        and dataframe-like objects use their column interface.

        Args:
            obj: Object to adapt for transformer field access.

        Returns:
            Adapter that exposes ``obj`` through the common field interface.

        Raises:
            ValueError: If ``obj`` is not a dictionary, Pydantic model, or
                dataframe-like object.
        """
        if isinstance(obj, dict):
            return DictAdapter(obj)
        if isinstance(obj, BaseModel):
            return PydanticAdapter(obj)
        if hasattr(obj, "__dataframe__") or hasattr(obj, "columns"):  # Polars detection
            return PolarsAdapter(obj)
        raise ValueError(f"Unsupported object type: {type(obj)}")

    def get(self, key: Hashable, default: Any = None) -> Any:
        """Get value by key with optional default."""
        return self._adapter.get(key, default)

    def set(self, key: Hashable, value: Any) -> None:
        """Set value by key."""
        self._adapter.set(key, value)

    def has_key(self, key: Hashable) -> bool:
        """Check if key exists."""
        return self._adapter.has_key(key)

    def keys(self) -> Iterator[Hashable]:
        """Get all keys."""
        return self._adapter.keys()

    def unwrap(self) -> Any:
        """Return the wrapped object, including any adapter-applied updates."""
        return self._adapter.unwrap()
