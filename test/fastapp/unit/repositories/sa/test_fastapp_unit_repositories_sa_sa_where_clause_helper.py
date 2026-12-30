from __future__ import annotations

from typing import Any, ClassVar, NoReturn

import sqlalchemy as sa
from sqlalchemy.dialects.mssql import dialect as MSSQLDialect
from sqlalchemy.orm import declarative_base

from gen_epix.fastapp import exc
from gen_epix.fastapp.repositories.sa.sa_where_clause_helper import (
    SAWhereClauseHelper,
)
from gen_epix.filter import (
    ComparisonOperator,
    CompositeFilter,
    LogicalOperator,
    NumberRangeFilter,
    NumberSetFilter,
)
from test.util.mock_compat import Mock

Base: Any = declarative_base()


class HelperRow(Base):
    __tablename__ = "where_clause_helper_row"
    __table_args__: ClassVar[tuple[Any, ...]] = tuple()

    id = sa.Column(sa.Integer, primary_key=True)
    score = sa.Column(sa.Integer, nullable=False)


def _build_in_clause(session: Any, column: Any, values: list[Any]) -> Any:
    del session
    return column.in_(values)


def test_get_where_clause_builds_composite_set_and_range_predicates() -> None:
    filter_ = CompositeFilter(
        filters=[
            NumberSetFilter(key="id", members=frozenset({1, 3})),
            NumberRangeFilter(
                key="score",
                lower_bound=2,
                lower_bound_censor=ComparisonOperator.GTE,
                upper_bound=6,
                upper_bound_censor=ComparisonOperator.ST,
            ),
        ],
        operator=LogicalOperator.AND,
    )

    clause = SAWhereClauseHelper.get_where_clause_from_filter(
        HelperRow, None, filter_, get_in_clause=_build_in_clause
    )
    compiled = clause.compile()

    assert "AND" in str(clause)
    parameter_values = list(compiled.params.values())
    assert sorted(value for value in parameter_values if isinstance(value, int)) == [
        2,
        6,
    ]
    assert [value for value in parameter_values if isinstance(value, list)] == [[1, 3]]


def test_prepare_statement_rewrites_largest_in_predicate_first() -> None:
    connection = Mock()
    connection.dialect = MSSQLDialect()
    created_values: list[list[Any]] = []

    def tagged_in(column: Any, values: list[Any], bind_name: str) -> Any:
        bind = sa.bindparam(
            f"planner_{bind_name}", values, type_=column.type, expanding=True
        )
        return column.in_(bind)

    def create_temp_table(
        connection: Any,
        column_type: sa.types.TypeEngine,
        values: list[Any],
        table_name: str | None,
    ) -> None:
        del connection, column_type, table_name
        created_values.append(values)

    def raise_error(message: str) -> NoReturn:
        raise exc.RepositoryServiceError("a07d7217", message)

    statement = sa.select(HelperRow.id).where(
        tagged_in(HelperRow.id, [f"id{i}" for i in range(8)], "large"),
        tagged_in(HelperRow.score, list(range(5)), "medium"),
        tagged_in(HelperRow.id, [f"other{i}" for i in range(3)], "small"),
        HelperRow.score == 10,
    )

    planned_statement = SAWhereClauseHelper._prepare_in_clause_parameters(
        connection,
        statement,
        max_parameters=10,
        bind_key_prefix="planner_",
        create_temp_table=create_temp_table,
        raise_parameter_budget_error=raise_error,
    )
    parameter_count = SAWhereClauseHelper._count_statement_parameters(
        planned_statement, MSSQLDialect()
    )

    assert parameter_count == 9
    assert created_values == [[f"id{i}" for i in range(8)]]
