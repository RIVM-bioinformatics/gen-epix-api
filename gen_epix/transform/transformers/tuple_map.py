"""Transformer for looking up tuples of source fields in a configured mapping."""

from collections.abc import Hashable
from dataclasses import dataclass
from typing import Any

from gen_epix.fastapp.enum import OnException
from gen_epix.transform.adapter import ObjectAdapter
from gen_epix.transform.transformer import Transformer


@dataclass
class _FieldMapping:
    """Store source, target, and combined field names for a mapping."""

    source: list[Hashable]
    target: list[Hashable]
    fields: list[Hashable]


@dataclass
class _TupleMapConfig:
    """Store the row, mapping, and fallback configuration for tuple lookup."""

    row: _FieldMapping
    mapping: _FieldMapping
    is_active_map_field: Hashable | None
    on_no_match: OnException
    default_values: tuple[Hashable, ...] | None
    case_sensitive: bool


class TupleMapTransformer(Transformer):
    """
    Encapsulates mapping source-field tuples to target-field tuples.

    The mapping is provided as rows containing source and target field values. Source
    and target field names can differ between input rows and mapping rows, and an
    optional active field can exclude inactive mappings.

    Default values:

    - When no mapping is found, default values are applied to the target fields if
      on_no_match=OnException.SET_DEFAULT.
    - default_values is part of the transformer configuration and must have the same
      length as row_tgt_fields.
    - When on_no_match=OnException.RAISE (the default), a ValueError is raised
      if no mapping is found.

    Case sensitivity:

    - Matching is case-insensitive by default (case_sensitive=False).
    - When case_sensitive=False, string source field values are lowercased before lookup;
      non-string values are unaffected.
    - Normalization is applied during mapping (at set_map and transform time), not at init.
    """

    def __init__(
        self,
        map_rows: list[dict[Hashable, Any]],
        row_src_fields: list[Hashable],
        row_tgt_fields: list[Hashable],
        map_src_fields: list[Hashable] | None = None,
        map_tgt_fields: list[Hashable] | None = None,
        name: str | None = None,
        is_active_map_field: Hashable | None = None,
        on_no_match: OnException = OnException.RAISE,
        default_values: tuple[Hashable, ...] | None = None,
        case_sensitive: bool = False,
    ) -> None:
        """
        Initialise the transformer with the provided mapping and field specifications.

        Args:
            map_rows: A list of dicts, where each dict contains the source and target
            field values for one mapping.
            row_src_fields: A list of field names for the source fields in the rows to
            be transformed.
            row_tgt_fields: A list of field names for the target fields in the rows to
            be transformed.
            map_src_fields: A list of field names for the source fields in the mapping.
            If None, defaults to row_src_fields.
            map_tgt_fields: A list of field names for the target fields in the mapping.
            If None, defaults to row_tgt_fields.
            name: An optional name for the transformer.
            is_active_map_field: An optional field name in the mapping that indicates
            whether a particular mapping should be applied or not. If provided, this
            field must be a boolean and only mappings with a True value will be applied.
            on_no_match: action when no mapping is found. Defaults to OnException.RAISE.
            default_values: Default values to apply to target fields when no mapping is
            found. Must be provided when on_no_match is OnException.SET_DEFAULT, and
            must have the same length as row_tgt_fields. If None is provided, the
            default will be an all-None tuple of the appropriate length.
            case_sensitive: If False, string source field values are lowercased before
            lookup. Defaults to False.
        """
        super().__init__(name)

        # Verify input
        n_tgt_fields = len(row_tgt_fields)
        if map_src_fields is None:
            map_src_fields = row_src_fields
        if map_tgt_fields is None:
            map_tgt_fields = row_tgt_fields
        if default_values is None:
            default_values = tuple([None] * n_tgt_fields)
        self._config = _TupleMapConfig(
            row=_FieldMapping(
                source=row_src_fields,
                target=row_tgt_fields,
                fields=row_src_fields + row_tgt_fields,
            ),
            mapping=_FieldMapping(
                source=map_src_fields,
                target=map_tgt_fields,
                fields=map_src_fields + map_tgt_fields,
            ),
            is_active_map_field=is_active_map_field,
            on_no_match=on_no_match,
            default_values=(
                tuple(default_values) if default_values is not None else None
            ),
            case_sensitive=case_sensitive,
        )
        self._verify_map_fields(map_src_fields, map_tgt_fields, is_active_map_field)
        self._verify_row_fields(row_src_fields, row_tgt_fields)
        self._verify_default_values(on_no_match, default_values)

        self.set_map(map_rows)

    def set_map(self, map_df: list[dict[Hashable, Any]]) -> None:
        """
        Replace the lookup map used by subsequent row transformations.

        Only active rows are included when an active-field was configured. Source
        keys are normalized according to the case-sensitivity setting.

        Args:
            map_df: Mapping rows containing all configured map source and target
                fields.

        Raises:
            KeyError: Raised when a mapping row is missing a configured field or
                duplicate source keys point to different target values.
            ValueError: Raised when an active-field value is not a boolean.
        """
        tuple_map: dict[tuple, tuple] = {}
        # Extract source and target tuples
        for row in map_df:
            for field in self._config.mapping.fields:
                if field not in row:
                    raise KeyError(
                        f"Transformer {self.name}: Missing field {field} in map row: {row}"
                    )
            if self._config.is_active_map_field is not None:
                is_active = row.get(self._config.is_active_map_field, True)
                if not isinstance(is_active, bool):
                    raise ValueError(
                        f"Transformer {self.name}: Active field "
                        f"{self._config.is_active_map_field} must be boolean"
                    )
                if not is_active:
                    continue
            key = self._normalize_key(
                tuple(row[x] for x in self._config.mapping.source)
            )
            value = tuple(row[x] for x in self._config.mapping.target)
            if key in tuple_map:
                if tuple_map[key] != value:
                    raise KeyError(
                        f"Transformer {self.name}: Duplicate mapping for map field {key}"
                    )
            else:
                tuple_map[key] = value
        self._map_df = map_df
        self._tuple_map = tuple_map

    def set_row_fields(
        self, row_src_fields: list[Hashable], row_tgt_fields: list[Hashable]
    ) -> None:
        """
        Update the row source and target fields.

        This allows row field names to change without changing the mapping itself, as
        long as the new field names are still present in the mapping.
        """
        self._verify_row_fields(row_src_fields, row_tgt_fields)
        self._config.row = _FieldMapping(
            source=row_src_fields,
            target=row_tgt_fields,
            fields=row_src_fields + row_tgt_fields,
        )

    def transform(self, obj: ObjectAdapter) -> ObjectAdapter:
        """Transform an adapted object using the configured tuple mapping.

        Target fields are added or updated in place. Missing mappings either raise or
        write configured defaults according to ``on_no_match``.

        Args:
            obj: Adapted object containing the configured source fields.

        Returns:
            The same adapter after its target fields are updated.

        Raises:
            ValueError: If no tuple mapping exists and ``on_no_match`` is ``RAISE``,
                or if the configured no-match behavior is unsupported.
        """
        key = self._normalize_key(tuple(obj.get(x) for x in self._config.row.source))
        if key not in self._tuple_map:
            if self._config.on_no_match == OnException.RAISE:
                raise ValueError(
                    f"Transformer {self.name}: Could not find mapping for object: {obj.unwrap()}"
                )
            if self._config.on_no_match == OnException.SET_DEFAULT:
                values = self._config.default_values
            else:
                raise ValueError(
                    "Transformer "
                    f"{self.name}: Invalid on_no_match value: "
                    f"{self._config.on_no_match}"
                )
        else:
            values = self._tuple_map[key]
        for field, value in zip(self._config.row.target, values):  # type: ignore[arg-type]
            obj.set(field, value)
        return obj

    def transform_row(self, row: dict) -> dict:
        """
        Transform a dictionary row in place and return the same dictionary.

        This is the row-oriented equivalent of transform for keyed values.
        """
        # The ObjectAdapter already wraps dicts transparently, extra computation is minimal
        self.transform(ObjectAdapter(row))
        return row

    def get_row_key(self, row: dict) -> dict:
        """
        Return the configured source-field values for a row without transforming it.

        The returned mapping can be used for mapping-key inspection without requiring
        callers to know the configured source field names.
        """
        return {x: row[x] for x in self._config.row.source}

    def _normalize_key(self, key: tuple) -> tuple:
        """Normalize string key elements when case-insensitive matching is enabled."""
        if self._config.case_sensitive:
            return key
        return tuple(x.lower() if isinstance(x, str) else x for x in key)

    def _verify_default_values(
        self,
        on_no_match: OnException,
        default_values: tuple[Hashable, ...] | None,
    ) -> None:
        """
        Validate the fallback values used when no tuple mapping is found.

        Args:
            on_no_match: Behavior to apply when no mapping is found.
            default_values: Fallback values for the configured target fields.

        Raises:
            ValueError: Raised when SET_DEFAULT lacks default values or the number of
                defaults does not match the configured target fields.
        """
        if on_no_match == OnException.SET_DEFAULT:
            if default_values is None:
                raise ValueError(
                    "default_values must be provided when on_no_match is SET_DEFAULT"
                )
            if len(default_values) != len(self._config.row.target):
                raise ValueError(
                    f"default_values length ({len(default_values)}) must match the "
                    f"number of target fields ({len(self._config.row.target)})"
                )

    def _verify_row_fields(
        self, row_src_fields: list[Hashable], row_tgt_fields: list[Hashable]
    ) -> None:
        """
        Validate row source and target fields against the transformer shape.

        Args:
            row_src_fields: Source fields to read from input rows.
            row_tgt_fields: Target fields to write to output rows.

        Raises:
            ValueError: Raised when row field counts differ from initialization or
                source and target field names are not unique.
        """
        n_src_fields = len(row_src_fields)
        if n_src_fields != len(self._config.row.source):
            raise ValueError(
                "New row source fields must have the same length as the original row "
                "source fields"
            )
        if len(set(row_src_fields)) < n_src_fields:
            raise ValueError(
                f"Row source column names are not unique: {row_src_fields}"
            )
        n_tgt_fields = len(row_tgt_fields)
        if n_tgt_fields != len(self._config.row.target):
            raise ValueError(
                "New row target fields must have the same length as the original row "
                "target fields"
            )
        if len(set(row_tgt_fields)) < n_tgt_fields:
            raise ValueError(
                f"Row target column names are not unique: {row_tgt_fields}"
            )
        row_fields = row_src_fields + row_tgt_fields
        if len(set(row_fields)) < n_src_fields + n_tgt_fields:
            raise ValueError(
                "Row source and target column names together must be unique"
            )

    def _verify_map_fields(
        self,
        map_src_fields: list[Hashable],
        map_tgt_fields: list[Hashable],
        is_active_map_field: Hashable | None,
    ) -> None:
        """
        Validate mapping fields against the configured row fields.

        Args:
            map_src_fields: Source fields used by mapping rows.
            map_tgt_fields: Target fields produced by mapping rows.
            is_active_map_field: Optional mapping-row field controlling activity.

        Raises:
            ValueError: Raised when map field counts differ from row field counts,
                map field names are not unique, or the active flag overlaps with map
                source or target fields.
        """
        if len(set(map_src_fields)) < len(map_src_fields):
            raise ValueError("Map source column names must be unique")
        if len(map_src_fields) != len(self._config.row.source):
            raise ValueError(
                "Map source columns has different length than row source columns"
            )
        if len(set(map_tgt_fields)) < len(map_tgt_fields):
            raise ValueError("Map target column names must be unique")
        if len(map_tgt_fields) != len(self._config.row.target):
            raise ValueError(
                "Map target columns has different length than row target columns"
            )
        map_fields = map_src_fields + map_tgt_fields
        if len(set(map_fields)) < (
            len(self._config.row.source) + len(self._config.row.target)
        ):
            raise ValueError(
                "Map source and target column names together must be unique"
            )
        if is_active_map_field is not None and is_active_map_field in map_fields:
            raise ValueError(
                "is_active_map_field must not be one of the map source or target fields"
            )
