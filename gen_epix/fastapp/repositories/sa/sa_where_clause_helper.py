"""Helpers for building and preparing SQLAlchemy where clauses."""

# Pylint flags the repository API parameter name `filter` as shadowing a builtin.
# pylint: disable=redefined-builtin

import math
import sqlite3
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, NoReturn

import sqlalchemy as sa
from sqlalchemy import Connection, select
from sqlalchemy.orm import Session
from sqlalchemy.sql import operators, visitors
from sqlalchemy.sql.elements import BinaryExpression, BindParameter
from sqlalchemy.sql.visitors import ExternallyTraversible

from gen_epix.fastapp import exc
from gen_epix.fastapp.repositories.sa.mapper import BaseSAMapper
from gen_epix.filter import (
    ComparisonOperator,
    CompositeFilter,
    ContainsStringFilter,
    EqualsFilter,
    ExistsFilter,
    Filter,
    LogicalOperator,
    NumberSetFilter,
    RangeFilter,
    StringSetFilter,
    UuidSetFilter,
)

InClauseFactory = Callable[[Session | None, Any, Iterable[Any]], Any]
TempTableFactory = Callable[
    [Connection, sa.types.TypeEngine, list[Any], str | None], Any
]
ParameterBudgetErrorHandler = Callable[[str], NoReturn]


@dataclass
class _InClauseCandidate:
    """Describe a parameterized IN predicate that may use a temporary table."""

    bind_key: str
    column: Any
    values: list[Any]
    occurrences: int = 1
    table_name: str | None = None
    temp_values: list[Any] | None = None
    temp_table: Any | None = None


class SAWhereClauseHelper:
    """Stateless SQLAlchemy filter and statement-parameter helpers."""

    _IN_CLAUSE_PARAMETER_PREFIX = "_gen_epix_in_clause_"
    _SQL_SERVER_MAX_PARAMETERS = 2100

    @staticmethod
    def get_where_clause_from_filter(
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: Filter,
        get_in_clause: InClauseFactory,
        column_function_map: dict[str, Callable] | None = None,
        session: Session | None = None,
    ) -> Any:
        """Convert a domain filter into a SQLAlchemy where clause.

        Args:
            row_class: The row class the filter applies to.
            mapper: The mapper of the row class, or None if filter keys are row
                field names.
            filter: The filter to convert.
            get_in_clause: Repository callback that constructs a tagged IN clause.
            column_function_map: Functions to apply to columns, by row field name.
            session: Repository context passed through to the IN-clause callback.

        Returns:
            The SQLAlchemy where clause.
        """
        return SAWhereClauseHelper._get_where_clause(
            row_class,
            mapper,
            filter,
            column_function_map or {},
            session,
            get_in_clause,
        )

    @staticmethod
    def _get_where_clause(
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: Filter,
        column_function_map: dict[str, Callable],
        session: Session | None,
        get_in_clause: InClauseFactory,
    ) -> Any:
        """Convert a filter tree to a where clause."""
        if isinstance(filter, CompositeFilter):
            return SAWhereClauseHelper._get_composite_where_clause(
                row_class,
                mapper,
                filter,
                column_function_map,
                session,
                get_in_clause,
            )
        result_column = SAWhereClauseHelper._get_filter_column(
            row_class, mapper, filter, column_function_map
        )
        invert = filter.invert
        if isinstance(filter, (StringSetFilter, NumberSetFilter, UuidSetFilter)):
            return SAWhereClauseHelper._get_set_where_clause(
                filter, result_column, invert, session, get_in_clause
            )
        if isinstance(filter, ExistsFilter):
            # SQLAlchemy overloads equality to build IS [NOT] NULL expressions.
            return result_column != None if not invert else result_column == None  # pylint: disable=singleton-comparison
        if isinstance(filter, EqualsFilter):
            return (
                result_column == filter.value
                if not invert
                else result_column != filter.value
            )
        if isinstance(filter, ContainsStringFilter):
            return (
                result_column.contains(filter.value)
                if not invert
                else ~result_column.contains(filter.value)
            )
        if isinstance(filter, RangeFilter):
            return SAWhereClauseHelper._get_range_where_clause(
                filter, result_column, invert
            )
        raise exc.InvalidArgumentsError(
            "880a6446", f"Unsupported filter type: {filter.__class__.__name__}"
        )

    @staticmethod
    def _get_composite_where_clause(
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: CompositeFilter,
        column_function_map: dict[str, Callable],
        session: Session | None,
        get_in_clause: InClauseFactory,
    ) -> Any:
        """Convert a composite filter and apply its inversion."""
        args = [
            SAWhereClauseHelper._get_where_clause(
                row_class,
                mapper,
                sub_filter,
                column_function_map,
                session,
                get_in_clause,
            )
            for sub_filter in filter.filters
        ]
        if filter.operator == LogicalOperator.AND:
            clause = sa.and_(*args)
        elif filter.operator == LogicalOperator.OR:
            clause = sa.or_(*args)
        else:
            raise exc.InvalidArgumentsError(
                "8f411a53", f"Unsupported filter operator: {filter.operator.value}"
            )
        return sa.not_(clause) if filter.invert else clause

    @staticmethod
    def _get_filter_column(
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: Filter,
        column_function_map: dict[str, Callable],
    ) -> Any:
        """Resolve a domain filter key to its SQLAlchemy column or expression."""
        filter_key = str(filter.get_key())
        row_field_name: str | None
        if mapper is None:
            row_field_name = filter_key
        else:
            row_field_name = mapper.get_mapped_field_name(filter_key)
        if row_field_name is None:
            raise exc.InvalidArgumentsError(
                "320f2bf7",
                f"Filter key '{filter.get_key()}' cannot be mapped to a row field name",
            )
        column = getattr(row_class, row_field_name)
        column_function = column_function_map.get(row_field_name)
        return column_function(column) if column_function else column

    @staticmethod
    def _get_set_where_clause(
        filter: StringSetFilter | NumberSetFilter | UuidSetFilter,
        column: Any,
        invert: bool,
        session: Session | None,
        get_in_clause: InClauseFactory,
    ) -> Any:
        """Build an IN predicate, converting Enum members when needed."""
        members = filter.members
        enum_class = getattr(column.type, "enum_class", None)
        if enum_class is not None:
            members = frozenset(enum_class(value) for value in members)
        clause = get_in_clause(session, column, list(members))
        return sa.not_(clause) if invert else clause

    @staticmethod
    def _get_range_where_clause(filter: RangeFilter, column: Any, invert: bool) -> Any:
        """Build lower and upper range predicates, including inversion."""
        args = []
        if filter.lower_bound is not None:
            if filter.lower_bound_censor == ComparisonOperator.GT:
                args.append(column > filter.lower_bound)
            elif filter.lower_bound_censor == ComparisonOperator.GTE:
                args.append(column >= filter.lower_bound)
        if filter.upper_bound is not None:
            if filter.upper_bound_censor == ComparisonOperator.ST:
                args.append(column < filter.upper_bound)
            elif filter.upper_bound_censor == ComparisonOperator.STE:
                args.append(column <= filter.upper_bound)
        if len(args) == 1:
            return sa.not_(args[0]) if invert else args[0]
        clause = sa.and_(*args)
        return sa.not_(clause) if invert else clause

    @staticmethod
    def _prepare_in_clause_parameters(
        connection: Connection,
        statement: Any,
        *,
        max_parameters: int,
        bind_key_prefix: str,
        create_temp_table: TempTableFactory,
        raise_parameter_budget_error: ParameterBudgetErrorHandler,
    ) -> Any:
        """Replace the largest eligible IN predicates until the statement fits."""
        dialect = connection.dialect
        dialect_limit = SAWhereClauseHelper._get_dialect_parameter_limit(
            connection, max_parameters
        )
        parameter_limit = min(max_parameters, dialect_limit)
        # Count expanded DBAPI slots, including binds from pagination and other filters.
        parameter_count = SAWhereClauseHelper._count_statement_parameters(
            statement, dialect
        )
        if parameter_count <= parameter_limit:
            return statement

        # Only these dialects have a supported temporary-table rewrite path.
        if dialect.name not in {"mssql", "sqlite"}:
            raise_parameter_budget_error(
                f"Statement has {parameter_count} parameters, exceeding the "
                f"configured limit of {parameter_limit} for {dialect.name}; "
                "temporary IN tables are not supported for this dialect",
            )

        candidates = SAWhereClauseHelper._get_in_clause_candidates(
            statement, bind_key_prefix
        )
        if not candidates:
            # Keep unreducible statements when they remain under the hard DB limit.
            if parameter_count > dialect_limit:
                raise_parameter_budget_error(
                    f"Statement has {parameter_count} parameters, exceeding the "
                    f"dialect limit of {dialect_limit} for {dialect.name}; "
                    "no eligible IN predicates can be converted",
                )
            return statement

        selected: dict[str, _InClauseCandidate] = {}
        planned_statement = statement
        # Replacing the largest sets first reduces the bind count with fewer tables.
        candidates.sort(
            key=lambda candidate: len(candidate.values) * candidate.occurrences,
            reverse=True,
        )
        for candidate in candidates:
            if not candidate.values:
                continue
            candidate.temp_values = SAWhereClauseHelper._get_comparable_values(
                candidate.column.type, candidate.values
            )
            if candidate.temp_values:
                table_prefix = "in_" if dialect.name == "sqlite" else "#in_"
                candidate.table_name = f"{table_prefix}{uuid.uuid4().hex}"
                candidate.temp_table = sa.table(
                    candidate.table_name,
                    sa.column("v", candidate.column.type),
                )
            selected[candidate.bind_key] = candidate
            planned_statement = SAWhereClauseHelper._replace_in_clause_candidates(
                statement, selected
            )
            # Recount the full statement because each replacement changes its binds.
            parameter_count = SAWhereClauseHelper._count_statement_parameters(
                planned_statement, dialect
            )
            if parameter_count <= parameter_limit:
                break

        # The rewrite threshold is conservative; fail only above the backend ceiling.
        if parameter_count > dialect_limit:
            raise_parameter_budget_error(
                f"Statement still has {parameter_count} parameters after "
                f"replacing eligible IN predicates; {dialect.name} limit is "
                f"{dialect_limit}",
            )

        # Defer temp-table DDL and inserts until the final plan has been checked.
        for candidate in selected.values():
            if candidate.temp_values:
                create_temp_table(
                    connection,
                    candidate.column.type,
                    candidate.temp_values,
                    candidate.table_name,
                )
        return planned_statement

    @staticmethod
    def _get_in_clause_candidates(
        statement: ExternallyTraversible, bind_key_prefix: str
    ) -> list[_InClauseCandidate]:
        """Collect this repository's expanding IN binds from a statement."""
        candidates: dict[str, _InClauseCandidate] = {}
        for element in visitors.iterate(statement):
            if not isinstance(element, BinaryExpression):
                continue
            if element.operator not in (operators.in_op, operators.not_in_op):
                continue
            bind = element.right
            if not isinstance(bind, BindParameter) or not bind.expanding:
                continue
            if not isinstance(bind.value, list):
                continue
            if not bind.key.startswith(bind_key_prefix):
                continue
            if bind.key in candidates:
                candidates[bind.key].occurrences += 1
            else:
                candidates[bind.key] = _InClauseCandidate(
                    bind.key, element.left, list(bind.value)
                )
        return list(candidates.values())

    @staticmethod
    def _replace_in_clause_candidates(
        statement: ExternallyTraversible,
        selected: dict[str, _InClauseCandidate],
    ) -> ExternallyTraversible:
        """Build a statement with selected IN predicates using table subqueries."""

        def replace(element: Any, **_kwargs: Any) -> Any | None:
            if not isinstance(element, BinaryExpression):
                return None
            if element.operator not in (operators.in_op, operators.not_in_op):
                return None
            bind = element.right
            if not isinstance(bind, BindParameter):
                return None
            candidate = selected.get(bind.key)
            if candidate is None:
                return None
            if candidate.temp_table is None:
                predicate = element.left.in_([])
            else:
                predicate = element.left.in_(select(candidate.temp_table.c.v))
            if element.operator is operators.not_in_op:
                return ~predicate
            return predicate

        options: dict[str, Any] = {}
        return visitors.replacement_traverse(statement, options, replace)

    @staticmethod
    def _get_dialect_parameter_limit(
        connection: Connection, fallback_limit: int
    ) -> int:
        """Return the backend parameter limit, or the configured fallback."""
        dialect = connection.dialect
        if dialect.name == "mssql":
            return SAWhereClauseHelper._SQL_SERVER_MAX_PARAMETERS
        if dialect.name == "sqlite":
            dbapi_connection = connection.connection.driver_connection
            try:
                if dbapi_connection is None:
                    raise AttributeError("SQLite DBAPI connection is unavailable")
                return int(
                    dbapi_connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
                )
            except (AttributeError, sqlite3.Error) as error:
                raise exc.RepositoryServiceError(
                    "78fedb06",
                    "Unable to determine SQLite's active variable-number limit",
                ) from error
        return fallback_limit

    @staticmethod
    def _count_statement_parameters(statement: Any, dialect: Any) -> int:
        """Count rendered DBAPI parameter slots, including expanded IN values."""
        compiled = statement.compile(
            dialect=dialect, compile_kwargs={"render_postcompile": True}
        )
        positiontup = getattr(compiled, "positiontup", None)
        if positiontup is not None:
            return len(positiontup)
        params = getattr(compiled, "params", None)
        if params is None:
            return 0
        if not isinstance(params, Mapping):
            raise TypeError("Compiled statement parameters must be a mapping")
        return len(params)

    @staticmethod
    def _get_comparable_values(
        type_: sa.types.TypeEngine, values: list[Any]
    ) -> list[Any]:
        """Return the values that a column of the given type can equal."""
        if isinstance(type_, sa.TypeDecorator):
            type_ = type_.impl_instance
        if not isinstance(type_, sa.Integer):
            return values
        comparable_values = []
        for value in values:
            if isinstance(value, float | Decimal):
                if not math.isfinite(value) or value % 1:
                    continue
                value = int(value)
            comparable_values.append(value)
        return comparable_values
