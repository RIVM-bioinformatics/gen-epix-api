"""SQLAlchemy repository implementation."""

import json
import math
import re
import sqlite3
import uuid
import warnings
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, NoReturn, Self, cast

import sqlalchemy as sa
from sqlalchemy import Connection, Engine, delete, event, inspect, select
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SAWarning
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.sql import operators, visitors
from sqlalchemy.sql.elements import BinaryExpression, BindParameter
from sqlalchemy.sql.visitors import ExternallyTraversible

from gen_epix.fastapp import exc
from gen_epix.fastapp._thread_state import ThreadStack
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.fastapp.enum import CrudOperation, IsolationLevel, IsolationLevelSet
from gen_epix.fastapp.model import Model
from gen_epix.fastapp.repositories.sa.engine_factory import EngineFactory
from gen_epix.fastapp.repositories.sa.mapper import (
    BaseSAMapper,
    BaseSAMapperFactory,
    SAMapper,
)
from gen_epix.fastapp.repositories.sa.unit_of_work import SAUnitOfWork
from gen_epix.fastapp.repository import BaseRepository
from gen_epix.fastapp.unit_of_work import BaseUnitOfWork
from gen_epix.filter import (
    ComparisonOperator,
    CompositeFilter,
    ContainsStringFilter,
    DateRangeFilter,
    DatetimeRangeFilter,
    EqualsBooleanFilter,
    EqualsFilter,
    EqualsNumberFilter,
    EqualsStringFilter,
    EqualsUuidFilter,
    ExistsFilter,
    Filter,
    LogicalOperator,
    NoFilter,
    NumberRangeFilter,
    NumberSetFilter,
    RangeFilter,
    StringSetFilter,
    UuidSetFilter,
)

# Key in the info of a pooled connection of the names of the temporary tables that
# get_in_clause created on it.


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


class SARepository(BaseRepository):
    """Encapsulates a SQLAlchemy-backed repository."""

    DEFAULT_MAX_INSERT_BATCH_SIZE = 2000
    # Application cap for all parameters in a statement. SQL Server's hard limit
    # is 2100, so this default leaves room for any driver-added parameters.
    DEFAULT_MAX_PARAMETERS_IN_CLAUSE = 2000
    DEFAULT_ISOLATION_LEVEL = IsolationLevel.SERIALIZABLE

    DEFAULT_IN_CLAUSE_TEMP_TABLES_KEY = "IN_CLAUSE_TEMP_TABLES"
    _IN_CLAUSE_PARAMETER_PREFIX = "_gen_epix_in_clause_"
    _SQL_SERVER_MAX_PARAMETERS = 2100

    @classmethod
    def _process_repository_params(
        cls, kwargs: dict[str, Any]
    ) -> tuple[list[Entity], str | None, dict[str, Any]]:
        """Helper method to process common repository parameters and handle connection string/file logic."""
        entities = kwargs.pop("entities", [])
        connection_string = kwargs.pop("connection_string", None)
        file = kwargs.pop("file", None)

        if connection_string is None and file:
            connection_string = f"sqlite:///{Path(file).resolve().as_posix()}"

        return entities, connection_string, kwargs

    @classmethod
    def create_repository(cls, **kwargs: Any) -> BaseRepository:
        """
        Create a repository instance from keyword arguments.

        Accepts either ``connection_string`` or ``file`` (SQLite path).
        """
        entities, connection_string, remaining_kwargs = cls._process_repository_params(
            kwargs
        )
        return cls.create_sa_repository(
            entities=entities,
            connection_string=connection_string,
            **remaining_kwargs,
        )

    @classmethod
    def clear_repository_content(cls, **kwargs: Any) -> None:
        """Delete all database objects associated with the repository.

        If ``alembic_schema`` is given, also drops that schema's
        ``alembic_version`` table and the schema itself, so a subsequent
        ``alembic upgrade head`` starts from a clean slate instead of being
        skipped because a stale version row is still on record.
        """
        alembic_schema: str | None = kwargs.pop("alembic_schema", None)
        entities, connection_string, remaining_kwargs = cls._process_repository_params(
            kwargs
        )
        if connection_string is None:
            raise ValueError("connection_string is required to clear an SARepository")
        # Get engine
        engine = EngineFactory.create_engine(connection_string, echo=False)
        try:
            cls._clear_repository_content(engine, entities, alembic_schema)
        finally:
            engine.dispose()

    @staticmethod
    def _clear_repository_content(
        engine: Engine,
        entities: list[Entity],
        alembic_schema: str | None,
    ) -> None:
        """Drop repository tables and an optional Alembic tracking schema."""
        # Get all actual table names from the database using schema names
        inspector = inspect(engine)
        actual_tables: set[tuple[str | None, str]] = set()
        schema_names = {x.schema_name for x in entities if x.persistable}
        for schema_name in schema_names:
            try:
                # Get all table names in this schema from the database
                table_names = inspector.get_table_names(schema=schema_name)
                for table_name in table_names:
                    actual_tables.add((schema_name, table_name))
            except Exception:  # pylint: disable=broad-except
                # Schema might not exist, continue
                continue

        # Drop all foreign key constraints from actual tables
        constraints = []
        for schema_name, table_name in actual_tables:
            try:
                for foreign_key in inspector.get_foreign_keys(
                    table_name, schema=schema_name
                ):
                    if foreign_key.get("name"):
                        constraints.append(
                            (
                                schema_name,
                                table_name,
                                cast(str, foreign_key["name"]),
                            )
                        )
            except Exception:  # pylint: disable=broad-except
                # Skip tables that can't be inspected
                continue

        # Drop all foreign key constraints using raw SQL
        if constraints:
            with engine.connect() as conn:
                # Detect database dialect for proper syntax
                dialect_name = conn.dialect.name.lower()
                identifier_preparer = conn.dialect.identifier_preparer
                transaction = conn.begin()
                try:
                    for schema_name, table_name, constraint_name in constraints:
                        try:
                            quoted_table_name = identifier_preparer.quote(table_name)
                            if schema_name is None:
                                qualified_table_name = quoted_table_name
                            else:
                                qualified_table_name = (
                                    f"{identifier_preparer.quote(schema_name)}."
                                    f"{quoted_table_name}"
                                )
                            quoted_constraint_name = identifier_preparer.quote(
                                constraint_name
                            )
                            # NOTE: Only tested with MS SQL Server
                            if dialect_name == "mssql" or dialect_name in (
                                "postgresql",
                                "postgres",
                                "redshift",
                            ):
                                sql = (
                                    f"ALTER TABLE {qualified_table_name} "
                                    f"DROP CONSTRAINT {quoted_constraint_name}"
                                )
                            elif dialect_name in ("mysql", "mariadb"):
                                sql = (
                                    f"ALTER TABLE {qualified_table_name} "
                                    f"DROP FOREIGN KEY {quoted_constraint_name}"
                                )
                            else:
                                sql = (
                                    f"ALTER TABLE {qualified_table_name} "
                                    f"DROP CONSTRAINT {quoted_constraint_name}"
                                )

                            conn.execute(sa.text(sql))
                        except Exception:  # pylint: disable=broad-except
                            # Some constraints might not exist, continue with others
                            continue
                    transaction.commit()
                except Exception:  # pylint: disable=broad-except
                    transaction.rollback()
                    raise

        # Drop all actual tables
        with engine.connect() as conn:
            for schema_name, table_name in actual_tables:
                try:
                    sa.Table(table_name, sa.MetaData(), schema=schema_name).drop(
                        conn, checkfirst=True
                    )
                except Exception:  # pylint: disable=broad-except
                    # Table might already be dropped, continue
                    continue
            conn.commit()

        # Drop schemas if they exist
        for schema_name in schema_names:
            if not schema_name:
                continue
            with engine.connect() as conn:
                try:
                    if conn.dialect.has_schema(conn, schema_name):
                        conn.execute(sa.schema.DropSchema(schema_name))
                        conn.commit()
                except Exception:  # pylint: disable=broad-except
                    # Schema might not exist or have other issues
                    continue

        # Drop the Alembic version-tracking table and schema, if requested
        if alembic_schema:
            with engine.connect() as conn:
                try:
                    sa.Table(
                        "alembic_version", sa.MetaData(), schema=alembic_schema
                    ).drop(conn, checkfirst=True)
                    conn.commit()
                except Exception:  # pylint: disable=broad-except
                    pass
                try:
                    if conn.dialect.has_schema(conn, alembic_schema):
                        conn.execute(sa.schema.DropSchema(alembic_schema))
                        conn.commit()
                except Exception:  # pylint: disable=broad-except
                    pass

    @classmethod
    def check_schema_matches(cls, **kwargs: Any) -> list[str]:
        """Compare each entity's expected table/columns against the live database.

        Returns a list of human-readable problems (missing tables, missing
        columns); empty if the schema matches. Does not assume the database
        already matches the entities - that's exactly what this detects.
        """
        entities, connection_string, _ = cls._process_repository_params(kwargs)
        if connection_string is None:
            raise ValueError(
                "connection_string is required to check an SARepository schema"
            )
        engine = EngineFactory.create_engine(connection_string, echo=False)
        try:
            inspector = inspect(engine)
            problems: list[str] = []
            for entity in entities:
                if not entity.persistable or not entity.db_model_class:
                    continue
                table = entity.db_model_class.__table__
                schema_name = entity.schema_name
                qualified_name = (
                    f"{schema_name}.{table.name}" if schema_name else table.name
                )
                try:
                    actual_tables = set(inspector.get_table_names(schema=schema_name))
                except Exception as e:  # pylint: disable=broad-except
                    problems.append(
                        f"schema {schema_name!r} could not be inspected: {e}"
                    )
                    continue
                if table.name not in actual_tables:
                    problems.append(f"table {qualified_name} does not exist")
                    continue
                actual_columns = {
                    c["name"]
                    for c in inspector.get_columns(table.name, schema=schema_name)
                }
                missing_columns = {c.name for c in table.columns} - actual_columns
                if missing_columns:
                    problems.append(
                        f"table {qualified_name} is missing column(s): "
                        f"{', '.join(sorted(missing_columns))}"
                    )
            return problems
        finally:
            engine.dispose()

    @classmethod
    def find_remaining_content(cls, **kwargs: Any) -> list[str]:
        """List the tables that ``clear_repository_content`` should have dropped.

        ``clear_repository_content`` ignores most errors, so a clear that was
        denied can go unnoticed. This checks afterwards that the schemas of
        the persistable entities, and ``alembic_schema`` if given, hold no
        tables at all, so legacy tables that are no longer an entity are
        checked too.

        Args:
            **kwargs: ``entities``, ``connection_string`` and optionally
                ``alembic_schema``, as for ``clear_repository_content``.

        Returns:
            One human-readable problem per table that still exists; empty if
            everything was cleared.

        Raises:
            ValueError: If no connection string is given.
        """
        alembic_schema: str | None = kwargs.pop("alembic_schema", None)
        entities, connection_string, _ = cls._process_repository_params(kwargs)
        if connection_string is None:
            raise ValueError(
                "connection_string is required to check an SARepository is cleared"
            )
        schema_names: list[str | None] = sorted(
            {x.schema_name for x in entities if x.persistable},
            key=lambda x: x or "",
        )
        if alembic_schema and alembic_schema not in schema_names:
            schema_names.append(alembic_schema)
        engine = EngineFactory.create_engine(connection_string, echo=False)
        try:
            inspector = inspect(engine)
            return [
                f"table {f'{schema_name}.' if schema_name else ''}{table_name} "
                "still exists"
                for schema_name in schema_names
                if schema_name is None or inspector.has_schema(schema_name)
                for table_name in sorted(inspector.get_table_names(schema=schema_name))
            ]
        finally:
            engine.dispose()

    def __init__(self, engine: Engine, **kwargs: Any):
        """Initialise the repository with the provided SQLAlchemy engine.

        Registers mappers for each persistable entity and creates per-
        isolation-level session factories.

        Raises:
            ArgumentError: A required isolation level is unsupported by the dialect.
        """
        # TODO: 2953 remove register_mappers argument
        register_mappers: bool = kwargs.pop("register_mappers", True)
        sa_mapper_factory: BaseSAMapperFactory | None = kwargs.pop(
            "sa_mapper_factory", None
        )
        # Add properties
        BaseRepository.__init__(self, **kwargs)
        self._engine = engine
        self._max_insert_batch_size: int = int(
            kwargs.get("max_insert_batch_size", self.DEFAULT_MAX_INSERT_BATCH_SIZE)
        )
        self._max_parameters_in_clause: int = int(
            kwargs.get(
                "max_parameter_batch_size", self.DEFAULT_MAX_PARAMETERS_IN_CLAUSE
            )
        )
        self._in_clause_temp_table_keys: str = kwargs.get(
            "in_clause_temp_table_key", self.DEFAULT_IN_CLAUSE_TEMP_TABLES_KEY
        )

        # These dialects report their supported levels without opening a connection.
        dialect = engine.dialect
        supported_levels = dialect.get_isolation_level_values(None)  # type: ignore[arg-type]
        self._default_isolation_level = self.DEFAULT_ISOLATION_LEVEL
        self._session_maker_by_isolation_level: dict[IsolationLevel, sessionmaker] = {}
        for isolation_level in IsolationLevel:
            sa_isolation_level = isolation_level.get_sqlalchemy_value()
            if (
                dialect.name == "sqlite"
                and isolation_level
                in IsolationLevelSet.SQLITE_SERIALIZABLE_FALLBACK.value
            ):
                sa_isolation_level = IsolationLevel.SERIALIZABLE.get_sqlalchemy_value()
            if sa_isolation_level not in supported_levels:
                if (
                    isolation_level is IsolationLevel.SNAPSHOT
                    and dialect.name != "mssql"
                ):
                    continue
                raise ArgumentError(
                    f"{dialect.name} does not support isolation level {sa_isolation_level!r} "
                    f"mapped from {isolation_level.name}. Supported levels: "
                    f"{', '.join(sorted(supported_levels))}."
                )
            self._session_maker_by_isolation_level[isolation_level] = sessionmaker(
                engine.execution_options(isolation_level=sa_isolation_level)
            )
        # The pool's own listeners: event.contains looks up the pool by id(), which
        # a new pool can share with a disposed one
        if self._drop_in_clause_temp_tables not in engine.pool.dispatch.checkin:
            event.listen(engine.pool, "checkin", self._drop_in_clause_temp_tables)
        if not event.contains(engine, "before_execute", self._before_execute):
            event.listen(engine, "before_execute", self._before_execute, retval=True)

        # Initialize remaining properties
        self._mapper_by_model: dict[type[Any], BaseSAMapper] = {}
        self._mapper_by_row: dict[type[Any], BaseSAMapper] = {}
        self._uow_state = ThreadStack[BaseUnitOfWork]()

        # Register mappers if necessary
        if register_mappers:
            if sa_mapper_factory is not None:
                entities: list[Entity] = kwargs.get("entities", [])
                field_name_map: dict[type[Model], dict[str, str]] = kwargs.get(
                    "field_name_map", {}
                )
                self._init_mappers(entities, field_name_map, sa_mapper_factory)
            else:
                self.register_mappers(**kwargs)

    @property
    def id(self) -> str:
        """Return the repository's unique identifier."""
        return self._id

    @property
    def name(self) -> str:
        """Return the repository's name."""
        return self._name

    @property
    def default_isolation_level(self) -> IsolationLevel:
        """Return the default isolation level for new sessions."""
        return self._default_isolation_level

    @default_isolation_level.setter
    def default_isolation_level(self, value: IsolationLevel) -> None:
        """Set the default isolation level for new sessions."""
        self._default_isolation_level = value

    def uow(
        self,
        **kwargs: Any,
    ) -> BaseUnitOfWork:
        """
        Return a unit-of-work context manager backed by an SA session.

        Nests within the active UoW when already inside a context.
        """
        stack = self._uow_state.stack
        if stack:
            # Nested within another context -> reuse the session of that context
            if kwargs:
                raise exc.RepositoryServiceError(
                    "b78b8c87",
                    "Cannot pass arguments when creating a nested UnitOfWork",
                )
            last_uow = cast(SAUnitOfWork, stack[-1])
            return SAUnitOfWork(
                last_uow.session,
                context_stack=stack,
            )
        isolation_level: IsolationLevel = kwargs.pop(
            "isolation_level", self._default_isolation_level
        )
        expire_on_commit: bool = kwargs.pop("expire_on_commit", True)
        return SAUnitOfWork(
            self.get_session(
                isolation_level=isolation_level,
                expire_on_commit=expire_on_commit,
                **kwargs,
            ),
            context_stack=stack,
        )

    def get_session(
        self,
        isolation_level: IsolationLevel | None = None,
        expire_on_commit: bool = False,
        **kwargs: Any,
    ) -> Session:
        """Create and return a new SA session at the given isolation level.

        Raises:
            ArgumentError: The requested isolation level is unavailable for this dialect.
        """
        isolation_level = isolation_level or self._default_isolation_level
        session_factory = self._session_maker_by_isolation_level.get(isolation_level)
        if session_factory is None:
            raise ArgumentError(
                f"{self._engine.dialect.name} does not support isolation level "
                f"{isolation_level.value!r}."
            )
        session: Session = session_factory(expire_on_commit=expire_on_commit)
        return session

    def _init_mappers(
        self,
        entities: list[Entity],
        field_name_map: dict[type[Model], dict[str, str]],
        sa_mapper_factory: BaseSAMapperFactory,
    ) -> None:
        """
        Create and register mappers for a list of entities using the given factory.

        The factory encapsulates all db-specific mapper construction, so SARepository
        has no knowledge of process fields or metadata field rules.
        """
        for entity in entities:
            if not entity.persistable:
                continue
            model_class = entity.model_class
            db_model_class = entity.db_model_class
            if not db_model_class:
                raise exc.RepositoryInitializationServiceError(
                    "d135c11c", f"Entity {entity.name} has no db_model_class set"
                )
            assert issubclass(model_class, Model)
            mapper = sa_mapper_factory.create_mapper(
                model_class,
                db_model_class,
                field_name_map=field_name_map.get(model_class),
            )
            self.register_mapper(mapper)

    # TODO: 2953 this can become a static "create_default_mappers" utility method that can be moved to BaseSAMapperFactory, producing a dict[type[Model], BaseSAMapper] that can be passed to the constructor as mentioned in the TODO in the __init__ method
    def register_mappers(
        self,
        entities: list[Entity] | None = None,
        field_name_map: dict[type[Model], dict[str, str]] | None = None,
        **kwargs: Any,
    ) -> None:
        """Default implementation to register standard mappers for a list of entities."""
        # Parse arguments
        entities = entities or []
        field_name_map = field_name_map or {}

        # Create and register mapper for each entity
        for entity in entities:
            if not entity.persistable:
                continue
            model_class = entity.model_class
            db_model_class = entity.db_model_class
            if not db_model_class:
                raise exc.RepositoryInitializationServiceError(
                    "5f725f7a", f"Entity {entity.name} has no db_model_class set"
                )
            assert issubclass(model_class, Model)
            mapper = SAMapper(
                model_class,
                db_model_class,
                field_name_map=field_name_map.get(model_class),
            )
            # TODO: 2953 skip this, instead add to output dict in the proposed static "create_default_mappers" utility method and pass to constructor as mentioned in the TODO in the __init__ method
            self.register_mapper(mapper)

    def get_mapper(self, model_class: type[Model]) -> BaseSAMapper:
        """Return the registered mapper for the given model class."""
        mapper = self._mapper_by_model.get(model_class)
        if not mapper:
            raise exc.RepositoryInitializationServiceError(
                "b8bd9844", f"No mapper set for Model {model_class}"
            )
        return mapper

    def register_mapper(self, mapper: BaseSAMapper) -> Self:
        """Register a mapper, enforcing uniqueness by row class and table."""
        for current_mapper in self._mapper_by_model.values():
            if current_mapper.row_class == mapper.row_class:
                raise exc.RepositoryInitializationServiceError(
                    "bd89986f", f"Mapper for {current_mapper.model_class} already set"
                )
            if (
                current_mapper.schema_name == mapper.schema_name
                and current_mapper.table_name == mapper.table_name
            ):
                raise exc.RepositoryInitializationServiceError(
                    "90c9edd0", f"Mapper for {current_mapper.model_class} already set"
                )
        model_class = mapper.model_class
        self._mapper_by_model[model_class] = mapper
        return self

    def to_sql(
        self,
        user_id: Hashable | None,
        model_class: type[Model],
        obj: Any | Iterable[Any],
        **kwargs: Any,
    ) -> Any | list[Any]:
        """Convert one or more model instances to their ORM row equivalents."""
        mapper = self._mapper_by_model[model_class]
        if isinstance(obj, model_class):
            return mapper.dump(user_id, obj, **kwargs)
        return [mapper.dump(user_id, x, **kwargs) for x in obj]

    def from_sql(
        self, model_class: type[Model], row: Any | Iterable[Any], **kwargs: Any
    ) -> Any | list[Any]:
        """Convert one or more ORM rows back to model instances."""
        mapper = self._mapper_by_model[model_class]
        if isinstance(row, Iterable):
            return [mapper.load(x, **kwargs) for x in row]
        return mapper.load(row, **kwargs)

    def crud(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        operation: CrudOperation,
        objs: Model | Iterable[Model] | None = None,
        obj_ids: Hashable | Iterable[Hashable] | None = None,
        return_id: bool = False,
        filter: Filter | None = None,
        limit: int = 0,
        offset: int = 0,
        **kwargs: Any,
    ) -> Any:
        """Dispatch a CRUD operation to the appropriate concrete method."""
        if not isinstance(uow, SAUnitOfWork):
            raise exc.RepositoryServiceError("ff17823b", f"Invalid UnitOfWork: {uow}")
        session = uow.session
        if limit < 0:
            raise exc.RepositoryServiceError("d9c8e5b3", "Limit cannot be negative")
        if offset < 0:
            raise exc.RepositoryServiceError("a4f1c9d2", "Offset cannot be negative")
        BaseRepository.verify_crud_args(model_class, objs, obj_ids, operation)
        match operation:
            case CrudOperation.CREATE_ONE:
                return self.create_one(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.CREATE_SOME:
                return self.create_some(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.READ_ONE:
                return self.read_one(model_class, obj_ids, session=session, **kwargs)  # type: ignore[arg-type]
            case CrudOperation.READ_SOME:
                return self.read_some(model_class, obj_ids, session=session, **kwargs)  # type: ignore[arg-type]
            case CrudOperation.READ_ALL:
                return self.read_all(
                    model_class,
                    filter,
                    session=session,
                    return_id=return_id,
                    limit=limit,
                    offset=offset,
                    **kwargs,
                )
            case CrudOperation.UPDATE_ONE:
                return self.update_one(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.UPDATE_SOME:
                return self.update_some(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.UPSERT_ONE:
                return self.upsert_one(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.UPSERT_SOME:
                return self.upsert_some(
                    model_class,
                    user_id,
                    objs,
                    session=session,
                    return_id=return_id,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.DELETE_ONE:
                return self.delete_one(
                    model_class,
                    user_id,
                    obj_ids,
                    session=session,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.DELETE_SOME:
                return self.delete_some(
                    model_class,
                    user_id,
                    obj_ids,
                    session=session,
                    **kwargs,  # type: ignore[arg-type]
                )
            case CrudOperation.DELETE_ALL:
                return self.delete_all(
                    model_class,
                    user_id,
                    filter,
                    session=session,
                    return_id=return_id,
                    limit=limit,
                    **kwargs,
                )
            case CrudOperation.EXISTS_ONE:
                return self.exists_one(model_class, obj_ids, session=session, **kwargs)  # type: ignore[arg-type]
            case CrudOperation.EXISTS_SOME:
                return self.exists_some(model_class, obj_ids, session=session, **kwargs)  # type: ignore[arg-type]
            case _:
                raise NotImplementedError(f"Operation {operation} not implemented")

    def create_one(
        self,
        model_class: type[Model],
        user_id: Hashable,
        obj: Model,
        return_id: bool = False,
        **kwargs: Any,
    ) -> Model | Hashable:
        """Persist a single model instance and return it (or its id)."""
        return self.create_some(
            model_class, user_id, [obj], return_id=return_id, **kwargs
        )[0]

    def create_some(
        self,
        model_class: type[Model],
        user_id: Hashable,
        objs: Iterable[Model],
        return_id: bool = False,
        **kwargs: Any,
    ) -> list[Model] | list[Hashable]:
        """Persist a batch of model instances, flushing in configurable chunks."""
        # Check arguments
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        flush = kwargs.get("flush", True)
        max_batch_size = self._max_insert_batch_size
        objs = objs if isinstance(objs, list) else list(objs)
        if not objs:
            return []

        # Check objs
        if not all(isinstance(x, model_class) for x in objs):
            raise ValueError(f"Not all objs are of type {model_class.__name__}")
        mapper = self.get_mapper(model_class)
        SARepository._verify_duplicate_ids(
            model_class, [mapper.get_id(obj) for obj in objs]
        )

        # Create rows

        def _execute(session: Session) -> list[Model] | list[Hashable]:
            """Execute the requested value."""
            rows = self.to_sql(user_id, model_class, objs)
            n_rows = len(rows)
            n_batches = (n_rows + max_batch_size - 1) // max_batch_size
            if not flush and n_batches > 1:
                raise exc.RepositoryServiceError(
                    "fa00ce85",
                    f"Creation of {n_rows} objects requires more than one (n={n_batches}) batches while flush={flush}",
                )
            for i in range(n_batches):
                slice_ = slice(
                    i * max_batch_size,
                    min((i + 1) * max_batch_size, n_rows),
                )
                rows_slice = rows[slice_]
                session.add_all(rows_slice)
                if flush:
                    session.flush()
            if return_id:
                return [mapper.get_row_id(x) for x in rows]
            return self.from_sql(model_class, rows)

        created_objs: list[Model] | list[Hashable] = self._execute_sa(
            session, _execute, kwargs
        )
        return created_objs

    def read_one(
        self, model_class: type[Model], obj_id: Hashable, **kwargs: Any
    ) -> Model:
        """Fetch a single model by id."""
        return self.read_some(model_class, [obj_id], **kwargs)[0]

    def read_some(
        self, model_class: type[Model], obj_ids: Iterable[Hashable], **kwargs: Any
    ) -> list[Model]:
        """Fetch models by id, in the order of obj_ids.

        Raises:
            InvalidIdsError: An object does not exist.
        """
        # Check arguments
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        obj_ids = obj_ids if isinstance(obj_ids, list) else list(obj_ids)
        SARepository._verify_duplicate_ids(model_class, obj_ids)
        # Retrieve rows and verify result
        mapper = self.get_mapper(model_class)

        def _execute(session: Session) -> list[Model]:
            """Execute the requested value."""
            rows, row_ids = self._in_session_read_some(mapper, session, obj_ids)

            # Reorder objs to guarantee same order as obj_ids and at the
            # same time detect missing objs
            map_to_index = {x: i for i, x in enumerate(row_ids)}
            objs = self.from_sql(
                model_class,
                [rows[map_to_index[x]] if x in map_to_index else None for x in obj_ids],
            )
            if any(x is None for x in objs):
                invalids_ids = [x for x, y in zip(obj_ids, objs) if y is None]
                invalids_ids_str = ", ".join([str(x) for x in invalids_ids])
                raise exc.InvalidIdsError(
                    "b7efa0d3",
                    f"{model_class} object(s) do not exist: {invalids_ids_str}",
                    ids=obj_ids,
                )
            return objs

        objs: list[Model] = self._execute_sa(session, _execute, kwargs)
        return objs

    def read_all(
        self,
        model_class: type[Model],
        filter: Filter | None,
        return_id: bool = False,
        limit: int = 0,
        offset: int = 0,
        **kwargs: Any,
    ) -> list[Model] | list[Hashable]:
        """
        Fetch all rows matching an optional filter, with limit/offset support.

        An ``obj_filter`` kwarg may apply additional Python-side filtering.
        """
        # Check arguments
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        # Retrieve rows and generate objs
        mapper = self.get_mapper(model_class)
        obj_filter: Filter | None = kwargs.get("obj_filter", None)
        limit = limit or -1
        offset = offset or 0
        return self._execute_sa(
            session,
            lambda current_session: self._execute_read_all(
                current_session,
                model_class,
                mapper,
                filter,
                obj_filter,
                return_id,
                limit,
                offset,
            ),
            kwargs,
        )

    @staticmethod
    def _add_read_all_sql_pagination(
        stmt: sa.Select, limit: int, offset: int
    ) -> sa.Select:
        """Apply SQL pagination when filtering is entirely database-side."""
        if limit > 0:
            stmt = stmt.limit(limit)
        if offset > 0:
            stmt = stmt.offset(offset)
        return stmt

    @staticmethod
    def _apply_read_all_obj_pagination(
        objs: list[Model], limit: int, offset: int
    ) -> list[Model]:
        """Apply pagination after Python-side object filtering."""
        if limit <= 0:
            return objs
        if offset > len(objs):
            return []
        if offset + limit > len(objs):
            return objs[offset:]
        return objs[offset : offset + limit]

    def _execute_read_all(
        self,
        session: Session,
        model_class: type[Model],
        mapper: BaseSAMapper,
        filter: Filter | None,
        obj_filter: Filter | None,
        return_id: bool,
        limit: int,
        offset: int,
    ) -> list[Model] | list[Hashable]:
        """Execute a read_all query and apply any Python-side filter.

        With a Python-side filter, entire rows are selected even when only ids are
        returned, so that the filter is applied to the rows of the same query. A
        second query on the selected ids would bind one parameter per id.
        """
        row_class = mapper.row_class
        ids_only = return_id and not obj_filter
        stmt = select(mapper.get_row_id_column() if ids_only else row_class)
        if not obj_filter:
            # Apply SQL pagination only when Python-side filtering is not needed.
            stmt = self._add_read_all_sql_pagination(stmt, limit, offset)
        if filter:
            stmt = stmt.where(
                self.get_where_clause_from_filter(
                    row_class, mapper, filter, session=session
                )
            )
        if ids_only:
            return [row[0] for row in session.execute(stmt).all()]
        rows = [row[0] for row in session.execute(stmt).all()]
        objs = cast(list[Model], self.from_sql(model_class, rows))
        if obj_filter:
            objs = cast(list[Model], list(obj_filter.filter_rows(objs, is_model=True)))
            objs = self._apply_read_all_obj_pagination(objs, limit, offset)
        if return_id:
            return [mapper.get_id(obj) for obj in objs]
        return objs

    def update_one(
        self, model_class: type[Model], user_id: Hashable, obj: Model, **kwargs: Any
    ) -> Model | Hashable:
        """Update a single model instance and return it (or its id)."""
        return self.update_some(model_class, user_id, [obj], **kwargs)[0]

    def update_some(
        self,
        model_class: type[Model],
        user_id: Hashable,
        objs: Iterable[Model],
        return_id: bool = False,
        **kwargs: Any,
    ) -> list[Model] | list[Hashable]:
        """Update existing rows in-place by loading and applying model changes."""
        # Check arguments
        objs = objs if isinstance(objs, list) else list(objs)
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        flush = kwargs.get("flush", True)
        # Retrieve row
        mapper = self.get_mapper(model_class)
        row_class = mapper.row_class
        SARepository._verify_duplicate_ids(
            model_class, [mapper.get_id(obj) for obj in objs]
        )

        def _execute(session: Session) -> list[Model] | list[Hashable]:
            """Execute the requested value."""
            obj_ids = [mapper.get_id(x) for x in objs]
            rows, row_ids = self._in_session_read_some(mapper, session, obj_ids)
            map_rows = dict(zip(row_ids, rows))
            for obj in objs:
                row = map_rows[mapper.get_id(obj)]
                mapper.update(user_id, obj, row)
            if flush:
                session.flush()
            if return_id:
                return obj_ids
            return self.from_sql(model_class, rows)

        updated_objs: list[Model] | list[Hashable] = self._execute_sa(
            session, _execute, kwargs
        )
        return updated_objs

    def upsert_one(
        self,
        model_class: type[Model],
        user_id: Hashable,
        obj: Model,
        return_id: bool = False,
        **kwargs: Any,
    ) -> Model | Hashable:
        """Insert or update a single model instance."""
        return self.upsert_some(
            model_class, user_id, [obj], return_id=return_id, **kwargs
        )[0]

    def upsert_some(
        self,
        model_class: type[Model],
        user_id: Hashable,
        objs: Iterable[Model],
        return_id: bool = False,
        **kwargs: Any,
    ) -> list[Model] | list[Hashable]:
        """Insert new objects and update existing ones in a single call."""
        objs = objs if isinstance(objs, list) else list(objs)
        if not objs:
            return []
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        flush = kwargs.get("flush", True)
        max_batch_size = self._max_insert_batch_size

        if not all(isinstance(x, model_class) for x in objs):
            raise ValueError(f"Not all objs are of type {model_class.__name__}")

        mapper = self.get_mapper(model_class)
        row_class = mapper.row_class
        SARepository._verify_duplicate_ids(
            model_class, [mapper.get_id(obj) for obj in objs]
        )

        def _execute(session: Session) -> list[Model] | list[Hashable]:
            """Execute the requested value."""
            obj_ids = [mapper.get_id(x) for x in objs]
            row_id_col = mapper.get_row_id_column()
            existing_ids = {
                row[0]
                for row in session.execute(
                    select(row_id_col).where(
                        self.get_in_clause(session, row_id_col, obj_ids)
                    )
                ).all()
            }

            new_objs = [o for o, oid in zip(objs, obj_ids) if oid not in existing_ids]
            existing_objs = [o for o, oid in zip(objs, obj_ids) if oid in existing_ids]

            new_rows: list[Any] = self.to_sql(user_id, model_class, new_objs)
            self._insert_upsert_rows(session, new_rows, max_batch_size, flush)
            updated_rows = self._update_upsert_rows(
                session, mapper, user_id, existing_objs, flush
            )

            row_by_id = {mapper.get_row_id(row): row for row in new_rows + updated_rows}
            all_rows = [row_by_id[obj_id] for obj_id in obj_ids]
            if return_id:
                return [mapper.get_row_id(x) for x in all_rows]
            return self.from_sql(model_class, all_rows)

        retval: list[Model] | list[Hashable] = self._execute_sa(
            session, _execute, kwargs
        )
        return retval

    @staticmethod
    def _insert_upsert_rows(
        session: Session, new_rows: list[Any], max_batch_size: int, flush: bool
    ) -> None:
        """Insert new SQL rows in batches."""
        n_rows = len(new_rows)
        n_batches = max(1, -(-n_rows // max_batch_size))  # ceiling division
        for batch_index in range(n_batches):
            row_slice = slice(
                batch_index * max_batch_size,
                min((batch_index + 1) * max_batch_size, n_rows),
            )
            session.add_all(new_rows[row_slice])
            if flush:
                session.flush()

    def _update_upsert_rows(
        self,
        session: Session,
        mapper: BaseSAMapper,
        user_id: Hashable,
        existing_objs: list[Model],
        flush: bool,
    ) -> list[Any]:
        """Update existing SQL rows."""
        if not existing_objs:
            return []
        existing_obj_ids = [mapper.get_id(obj) for obj in existing_objs]
        all_rows, all_row_ids = self._in_session_read_some(
            mapper, session, existing_obj_ids
        )
        map_rows = dict(zip(all_row_ids, all_rows))
        for obj in existing_objs:
            row = map_rows[mapper.get_id(obj)]
            mapper.update(user_id, obj, row)
        if flush:
            session.flush()
        return all_rows

    def delete_one(
        self,
        model_class: type[Model],
        user_id: Hashable,
        row_id: Hashable,
        **kwargs: Any,
    ) -> Hashable:
        """Delete a single row by id and return that id."""
        return self.delete_some(model_class, user_id, [row_id], **kwargs)[0]

    def delete_some(
        self,
        model_class: type[Model],
        user_id: Hashable,
        row_ids: Iterable[Hashable],
        **kwargs: Any,
    ) -> list[Hashable]:
        """Delete the specified rows after confirming they exist."""
        # Check arguments
        row_ids = row_ids if isinstance(row_ids, list) else list(row_ids)
        SARepository._verify_duplicate_ids(model_class, row_ids)
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        flush = kwargs.get("flush", True)
        # Delete rows
        mapper = self.get_mapper(model_class)
        row_class = mapper.row_class

        def _execute(session: Session) -> None:
            """Execute the requested value."""
            is_existing = self.exists_some(model_class, row_ids, session=session)
            if not all(is_existing):
                invalid_ids = [x for x, y in zip(row_ids, is_existing) if not y]
                invalid_ids_str = ", ".join([str(x) for x in invalid_ids])
                raise exc.InvalidIdsError(
                    "8e431d94",
                    f"{model_class} object(s) do not exist: {invalid_ids_str}",
                    ids=invalid_ids,
                )
            id_column = mapper.get_row_id_column()
            session.execute(
                delete(row_class).where(self.get_in_clause(session, id_column, row_ids))
            )
            if flush:
                session.flush()

        self._execute_sa(session, _execute, kwargs)
        return row_ids

    def delete_all(
        self,
        model_class: type[Model],
        user_id: Hashable,
        filter: Filter | None,
        return_id: bool = False,
        limit: int = 0,
        **kwargs: Any,
    ) -> list[Hashable] | None:
        """Delete all rows, optionally filtered and limited.

        A repository-side filter becomes the WHERE clause of the DELETE itself, and
        the ids of the deleted rows come back from that same statement (``RETURNING``,
        on SQL Server ``OUTPUT DELETED``). No id is bound as a parameter, so the
        number of deleted rows is not bounded by the database's parameter limit.
        On SQL Server ``OUTPUT`` without ``INTO`` is refused for a table with
        triggers; none of the gen-epix tables has one.

        A Python-side filter (``obj_filter``) cannot be expressed in SQL: the rows
        matching the repository-side filter are read, the Python-side filter selects
        among them, and the selected ids are deleted with ``get_in_clause``.

        Args:
            model_class: Model whose rows are deleted.
            user_id: Executing user.
            filter: Optional repository-side filter.
            return_id: Return the ids of the deleted rows.
            limit: Delete at most this many rows when greater than zero. Repeating
                the call until fewer than ``limit`` rows are deleted removes all
                matching rows in bounded batches.
            **kwargs: ``session`` and ``obj_filter``.

        Returns:
            The deleted ids with ``return_id``, otherwise None.
        """
        session: Session = kwargs.get("session")  # type: ignore[assignment]
        mapper = self.get_mapper(model_class)
        row_class = mapper.row_class
        id_column = mapper.get_row_id_column()
        obj_filter: Filter | None = kwargs.get("obj_filter", None)

        def _execute(session: Session) -> list[Hashable] | None:
            """Execute the requested value."""
            if obj_filter:
                return self._delete_all_with_obj_filter(
                    session, model_class, mapper, filter, obj_filter, return_id, limit
                )
            where_clause = (
                self.get_where_clause_from_filter(
                    row_class, mapper, filter, session=session
                )
                if filter
                else None
            )
            if limit > 0:
                # Delete a batch: the rows to delete are selected by a subquery, so
                # that neither their ids nor the limit end up as an IN list
                subquery = select(id_column).limit(limit)
                if where_clause is not None:
                    subquery = subquery.where(where_clause)
                where_clause = id_column.in_(subquery)
            stmt = delete(row_class)
            if where_clause is not None:
                stmt = stmt.where(where_clause)
            if not return_id:
                session.execute(stmt)
                return None
            if session.get_bind().dialect.delete_returning:
                return [row[0] for row in session.execute(stmt.returning(id_column))]
            # Dialect without DELETE ... RETURNING: read the ids with the same WHERE
            # clause, in the same transaction, then delete. Best effort, and not
            # covered by tests: every dialect we support has RETURNING. The ids may
            # differ from the deleted rows: with a limit the subquery has no ORDER
            # BY, so the two statements may pick different rows, and rows inserted
            # by another transaction between them are deleted but not returned.
            select_stmt = select(id_column)
            if stmt.whereclause is not None:
                select_stmt = select_stmt.where(stmt.whereclause)
            row_ids = [row[0] for row in session.execute(select_stmt).all()]
            session.execute(stmt)
            return row_ids

        return self._execute_sa(session, _execute, kwargs)

    def _delete_all_with_obj_filter(
        self,
        session: Session,
        model_class: type[Model],
        mapper: BaseSAMapper,
        filter: Filter | None,
        obj_filter: Filter,
        return_id: bool,
        limit: int,
    ) -> list[Hashable] | None:
        """Delete the rows matching a filter that is partly applied in Python.

        The ids are selected by ``read_all``'s logic and deleted in one statement.
        """
        row_ids = cast(
            list[Hashable],
            self._execute_read_all(
                session,
                model_class,
                mapper,
                filter,
                obj_filter,
                True,
                limit or -1,
                0,
            ),
        )
        if row_ids:
            id_column = mapper.get_row_id_column()
            session.execute(
                delete(mapper.row_class).where(
                    self.get_in_clause(session, id_column, row_ids)
                )
            )
        return row_ids if return_id else None

    def exists_one(
        self, model_class: type[Model], obj_id: Hashable, **kwargs: Any
    ) -> bool:
        """Return True if the row for the given id exists."""
        return self.exists_some(model_class, [obj_id], **kwargs)[0]

    def exists_some(
        self, model_class: type[Model], obj_ids: Iterable[Hashable], **kwargs: Any
    ) -> list[bool]:
        """Return a per-id existence flag list in the same order as obj_ids."""
        session: Session = kwargs.get("session")  # type: ignore[assignment]

        mapper = self.get_mapper(model_class)
        row_class = mapper.row_class
        obj_ids = obj_ids if isinstance(obj_ids, list) else list(obj_ids)
        SARepository._verify_duplicate_ids(model_class, obj_ids)

        def _execute(session: Session) -> list[bool]:
            """Execute the requested value."""
            row_id_col = mapper.get_row_id_column()
            rows: Sequence = session.execute(
                select(row_id_col).where(
                    self.get_in_clause(session, row_id_col, obj_ids)
                )
            ).all()
            found_obj_ids = {x[0] for x in rows}
            is_existing_obj = [x in found_obj_ids for x in obj_ids]
            return is_existing_obj

        retval: list[bool] = self._execute_sa(session, _execute, kwargs)
        return retval

    def read_fields(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable | None,
        model_class: type[Model],
        field_names: list[str],
        filter: Filter | None = None,
        **kwargs: Any,
    ) -> Iterable[tuple[Any, ...]]:
        """Read a projection of specific fields, optionally filtered."""
        if not isinstance(uow, SAUnitOfWork):
            raise exc.RepositoryServiceError("4afb32de", f"Invalid UnitOfWork: {uow}")
        mapper = self.get_mapper(model_class)
        field_name_map = mapper.get_field_name_map()
        row_field_names = [field_name_map[x] for x in field_names]
        row_class = mapper.row_class

        def _execute(session: Session) -> Iterable[tuple[Any, ...]]:
            """Execute the requested value."""
            stmt = select(*[getattr(row_class, x) for x in row_field_names])
            if filter:
                # Convert filter to where clause and add to statement
                stmt = stmt.where(
                    self.get_where_clause_from_filter(
                        row_class, mapper, filter, session=session
                    )
                )
            for row in session.execute(stmt):
                yield tuple(row)

        retval: Iterable[tuple[Any, ...]] = self._execute_sa(
            uow.session, _execute, kwargs
        )
        return retval

    def split_filter(
        self, model_class: type[Model], filter: Filter | None
    ) -> tuple[Filter | None, Filter | None]:
        """Split a filter into a SQL where-clause part and a Python remainder."""
        if not filter:
            return None, None
        field_name_map = self.get_mapper(model_class).get_field_name_map()
        return self._split_filter_recursion(field_name_map, filter)

    def get_where_clause_from_filter(
        self,
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: Filter,
        column_function_map: dict[str, Callable] | None = None,
        session: Session | None = None,
    ) -> Any:
        """Recursively convert a Filter tree to a SQLAlchemy where-clause.

        Args:
            row_class: The row class the filter applies to.
            mapper: The mapper of the row class, or None if the filter keys are
                row field names.
            filter: The filter to convert.
            column_function_map: Functions to apply to a column, by row field name.
            session: The existing repository call context. Temporary-table
                planning runs on the complete statement at execution time.

        Returns:
            The where-clause.

        Raises:
            InvalidArgumentsError: The filter is not supported.
        """
        return self._get_where_clause(
            row_class,
            mapper,
            filter,
            column_function_map or {},
            session,
        )

    def _get_where_clause(
        self,
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: Filter,
        column_function_map: dict[str, Callable],
        session: Session | None,
    ) -> Any:
        """Convert a Filter tree to a where-clause; see get_where_clause_from_filter."""
        if isinstance(filter, CompositeFilter):
            return self._get_composite_where_clause(
                row_class,
                mapper,
                filter,
                column_function_map,
                session,
            )
        result_column = self._get_filter_column(
            row_class, mapper, filter, column_function_map
        )
        invert = filter.invert
        if isinstance(filter, (StringSetFilter, NumberSetFilter, UuidSetFilter)):
            return self._get_set_where_clause(
                filter,
                result_column,
                invert,
                session,
            )
        if isinstance(filter, ExistsFilter):
            return result_column != None if not invert else result_column == None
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
            return self._get_range_where_clause(filter, result_column, invert)
        raise exc.InvalidArgumentsError(
            "880a6446", f"Unsupported filter type: {filter.__class__.__name__}"
        )

    def _get_composite_where_clause(
        self,
        row_class: type,
        mapper: BaseSAMapper | None,
        filter: CompositeFilter,
        column_function_map: dict[str, Callable],
        session: Session | None,
    ) -> Any:
        """Convert a composite filter and apply its inversion."""
        args = [
            self._get_where_clause(
                row_class,
                mapper,
                sub_filter,
                column_function_map,
                session,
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
        if mapper is None:
            # Row field name assumed as filter key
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

    def _get_set_where_clause(
        self,
        filter: StringSetFilter | NumberSetFilter | UuidSetFilter,
        column: Any,
        invert: bool,
        session: Session | None,
    ) -> Any:
        """Build an IN predicate, converting Enum members when needed."""
        members = filter.members
        # Handle Enum types by converting the members to the corresponding Enum values
        enum_class = getattr(column.type, "enum_class", None)
        if enum_class is not None:
            members = frozenset(enum_class(value) for value in members)
        clause = self.get_in_clause(session, column, list(members))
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

    def _split_filter_recursion(
        self, field_name_map: dict[str, str], filter: Filter
    ) -> tuple[Filter | None, Filter | None]:
        """
        Recursively partition a filter into a SQL-expressible subtree and
        a remainder to be evaluated in Python.

        """
        if not isinstance(filter, CompositeFilter):
            return self._split_leaf_filter(field_name_map, filter)
        if filter.operator == LogicalOperator.OR:
            return self._split_or_filter(field_name_map, filter)
        if filter.operator == LogicalOperator.AND:
            return self._split_and_filter(field_name_map, filter)
        # Filter cannot be converted due to unsupported operator
        return None, filter

    def _split_leaf_filter(
        self, field_name_map: dict[str, str], filter: Filter
    ) -> tuple[Filter | None, Filter | None]:
        """Map a supported leaf filter to its SQL model field."""
        map_key_only_classes = (
            ExistsFilter,
            EqualsBooleanFilter,
            EqualsNumberFilter,
            EqualsStringFilter,
            EqualsUuidFilter,
            ContainsStringFilter,
            StringSetFilter,
            NumberSetFilter,
            UuidSetFilter,
            DateRangeFilter,
            DatetimeRangeFilter,
            NumberRangeFilter,
        )
        if isinstance(filter, NoFilter) and not filter.invert:
            # Selects every row: neither a where-clause nor a Python filter
            return None, None
        mapped_key = field_name_map.get(str(filter.get_key()))
        if not mapped_key:
            # Field name cannot be mapped
            return None, filter
        for filter_class in map_key_only_classes:
            if isinstance(filter, filter_class):
                values = filter.model_dump()
                values["key"] = mapped_key
                return filter_class(**values), None
        # Filter cannot be converted
        return None, filter

    def _split_or_filter(
        self, field_name_map: dict[str, str], filter: CompositeFilter
    ) -> tuple[Filter | None, Filter | None]:
        """Push an OR filter to SQL only when every branch is translatable."""
        where_clause_filters: list[Filter] = []
        for sub_filter in filter.filters:
            where_clause_filter, remainder_filter = self._split_filter_recursion(
                field_name_map, sub_filter
            )
            if remainder_filter is not None or where_clause_filter is None:
                return None, filter
            where_clause_filters.append(where_clause_filter)
        return (
            CompositeFilter(
                filters=where_clause_filters,
                operator=LogicalOperator.OR,
                invert=filter.invert,
            ),
            None,
        )

    def _split_and_filter(
        self, field_name_map: dict[str, str], filter: CompositeFilter
    ) -> tuple[Filter | None, Filter | None]:
        """Split SQL-compatible and Python-only branches of an AND filter."""
        where_clause_filters: list[Filter] = []
        remainder_filters: list[Filter] = []
        for sub_filter in filter.filters:
            where_clause_filter, remainder_filter = self._split_filter_recursion(
                field_name_map, sub_filter
            )
            if where_clause_filter:
                where_clause_filters.append(where_clause_filter)
            if remainder_filter:
                remainder_filters.append(remainder_filter)
        if filter.invert and remainder_filters:
            return None, filter
        return (
            self._combine_and_filters(where_clause_filters, invert=filter.invert),
            self._combine_and_filters(remainder_filters),
        )

    @staticmethod
    def _combine_and_filters(
        filters: list[Filter], invert: bool = False
    ) -> Filter | None:
        """Return no filter, the sole filter, or an AND composite as appropriate."""
        if not filters:
            return None
        if len(filters) == 1:
            return (
                filters[0]
                if not invert
                else CompositeFilter(
                    filters=filters, operator=LogicalOperator.AND, invert=True
                )
            )
        return CompositeFilter(
            filters=filters, operator=LogicalOperator.AND, invert=invert
        )

    def print_db_content(self, model_class: type[Model], **kwargs: Any) -> None:
        """Helper method for debugging."""
        header = kwargs.get("header", "")
        mapper = self.get_mapper(model_class)
        tables_classes = [
            mapper.row_class,
        ]
        row_sets: list[list[Model]] = []
        with self.get_session() as session:
            for table_class in tables_classes:
                row_sets.append(list(session.query(table_class)) if table_class else [])
            session.commit()
            for table_class, row_set in zip(tables_classes, row_sets):
                if not table_class:
                    continue
                if not row_set:
                    print(f"{header}empty {table_class}")
                for row in row_set:
                    print(f"{header}{row}")

    def verify_valid_ids(
        self,
        uow: BaseUnitOfWork,
        user_id: Hashable,
        model_class: type[Model],
        obj_ids: Iterable[Hashable],
        verify_exists: bool = True,
        verify_duplicate: bool = True,
    ) -> None:
        """Verify that obj_ids are unique and/or exist in the database."""
        # Check arguments
        if not verify_exists and not verify_duplicate:
            return
        if not isinstance(obj_ids, list):
            obj_ids = list(obj_ids)
        obj_ids_set = set(obj_ids)
        if verify_duplicate and len(obj_ids) != len(obj_ids_set):
            seen = set()
            duplicate_obj_ids = [
                x
                for x in obj_ids
                if x in seen or seen.add(x)  # type: ignore[func-returns-value]
            ]
            raise exc.DuplicateIdsError(
                "aac3e2af", "obj_ids is not unique", ids=duplicate_obj_ids
            )
        # Verify existence of objs
        if verify_exists:
            try:
                self.crud(
                    uow,
                    user_id,
                    model_class,
                    CrudOperation.READ_SOME,
                    obj_ids=list(obj_ids_set),
                )
            except exc.InvalidIdsError as e:
                # TODO: determine invalid obj_ids and pass them to the exception
                raise exc.InvalidIdsError(
                    "e1eb6e15", "Invalid obj_ids", ids=None
                ) from e

    def get_in_clause(
        self, session: Session | None, column: Any, values: Iterable[Any]
    ) -> Any:
        """Return a parameterized ``column IN values`` predicate.

        Temporary-table planning happens just before the complete statement is
        executed, so parameters from every predicate and pagination clause count
        toward the same limit. The ``session`` argument is retained for callers;
        the engine execution hook uses the statement's active connection.

        Args:
            session: Retained for compatibility with existing repository callers.
            column: The column, or column expression, to compare.
            values: The values to compare with. Duplicates are ignored.

        Returns:
            An expanding-bind IN clause marked for statement-level planning.
        """
        del session
        unique_values = list(dict.fromkeys(values))
        bind_key = f"{self._IN_CLAUSE_PARAMETER_PREFIX}{id(self):x}_{uuid.uuid4().hex}"
        values_bind = sa.bindparam(
            bind_key, unique_values, type_=column.type, expanding=True
        )
        return column.in_(values_bind)

    def _before_execute(
        self,
        connection: Connection,
        clause_element: Any,
        multiparams: Any,
        params: Any,
        execution_options: Any,
    ) -> tuple[Any, Any, Any]:
        """Plan marked IN predicates against the complete statement's limit."""
        del execution_options
        clause_element = self._prepare_in_clause_parameters(connection, clause_element)
        return clause_element, multiparams, params

    def _raise_parameter_budget_error(self, message: str) -> NoReturn:
        """Log and raise when a statement cannot fit the parameter budget."""
        if self.logger is not None:
            self.logger.error(message)
        raise exc.RepositoryServiceError("a07d7217", message)

    def _prepare_in_clause_parameters(
        self, connection: Connection, statement: Any
    ) -> Any:
        """Replace the largest eligible IN predicates until the statement fits."""
        dialect = connection.dialect
        dialect_limit = self._get_dialect_parameter_limit(connection)
        parameter_limit = min(self._max_parameters_in_clause, dialect_limit)
        # Count expanded DBAPI slots, including binds from pagination and other filters.
        parameter_count = self._count_statement_parameters(statement, dialect)
        if parameter_count <= parameter_limit:
            return statement

        # Only these dialects have a supported temporary-table rewrite path.
        if dialect.name not in {"mssql", "sqlite"}:
            self._raise_parameter_budget_error(
                f"Statement has {parameter_count} parameters, exceeding the "
                f"configured limit of {parameter_limit} for {dialect.name}; "
                "temporary IN tables are not supported for this dialect",
            )

        candidates = self._get_in_clause_candidates(statement)
        if not candidates:
            # Keep unreducible statements when they remain under the hard DB limit.
            if parameter_count > dialect_limit:
                self._raise_parameter_budget_error(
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
            candidate.temp_values = self._get_comparable_values(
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
            planned_statement = self._replace_in_clause_candidates(statement, selected)
            # Recount the full statement because each replacement changes its binds.
            parameter_count = self._count_statement_parameters(
                planned_statement, dialect
            )
            if parameter_count <= parameter_limit:
                break

        # The rewrite threshold is conservative; fail only above the backend ceiling.
        if parameter_count > dialect_limit:
            self._raise_parameter_budget_error(
                f"Statement still has {parameter_count} parameters after "
                f"replacing eligible IN predicates; {dialect.name} limit is "
                f"{dialect_limit}",
            )

        # Defer temp-table DDL and inserts until the final plan has been checked.
        for candidate in selected.values():
            if candidate.temp_values:
                self._create_in_clause_temp_table(
                    connection,
                    candidate.column.type,
                    candidate.temp_values,
                    candidate.table_name,
                )
        return planned_statement

    def _get_in_clause_candidates(
        self, statement: ExternallyTraversible
    ) -> list[_InClauseCandidate]:
        """Collect this repository's expanding IN binds from a statement."""
        prefix = f"{self._IN_CLAUSE_PARAMETER_PREFIX}{id(self):x}_"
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
            if not bind.key.startswith(prefix):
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
        statement: ExternallyTraversible, selected: dict[str, _InClauseCandidate]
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

    def _get_dialect_parameter_limit(self, connection: Connection) -> int:
        """Return the backend parameter limit, or the configured fallback."""
        dialect = connection.dialect
        if dialect.name == "mssql":
            return self._SQL_SERVER_MAX_PARAMETERS
        if dialect.name == "sqlite":
            dbapi_connection = connection.connection.driver_connection
            try:
                if dbapi_connection is None:
                    raise AttributeError("SQLite DBAPI connection is unavailable")
                sqlite_limit = int(
                    dbapi_connection.getlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER)
                )
            except (AttributeError, sqlite3.Error) as error:
                raise exc.RepositoryServiceError(
                    "78fedb06",
                    "Unable to determine SQLite's active variable-number limit",
                ) from error
            return sqlite_limit
        return self._max_parameters_in_clause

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
        """Return the values that a column of the given type can equal.

        A temporary table stores the values in a column of the compared column's
        type. For an integer column a fractional number cannot be stored, and
        cannot equal any row either, so it is left out; a whole one becomes an
        int. The result of IN and NOT IN is then that of a plain IN.

        Args:
            type_: The type of the compared column.
            values: The values to compare with, without duplicates.

        Returns:
            The values to put in the temporary table.
        """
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

    def _create_in_clause_temp_table(
        self,
        connection: Connection,
        type_: sa.types.TypeEngine,
        values: list[Any],
        table_name: str | None = None,
    ) -> sa.Table:
        """Create and fill a temporary table with one column ``v`` of the given type.

        The table gets its own MetaData, so that nothing is added to the models'
        metadata. A string column gets no maximum length, so that a longer value
        is not truncated to one that a row may equal.

        On SQL Server the string column keeps the collation of the compared column,
        or gets the database's instead of tempdb's, so that the comparison cannot
        fail on a collation conflict. The values are sent as one JSON array
        parameter and inserted with ``INSERT ... SELECT CAST(value AS <type>) FROM
        OPENJSON(?)``: one statement whatever the number of values, and about four
        times faster than multi-row INSERTs (LSP-4404 benchmark). Each value is
        first converted by the column type's own bind processor, as for any
        parameter. On SQLite, which runs in the process, the values are inserted
        with one executemany.

        Args:
            connection: The connection that holds the table.
            type_: The type of the compared column.
            values: The values to insert, without duplicates.
            table_name: A name selected while planning the target statement.

        Returns:
            The table, registered on the connection for dropping when it returns
            to the pool.
        """
        dialect = connection.dialect
        if isinstance(type_, sa.String) and not isinstance(type_, sa.Enum):
            type_ = type_.copy()
            type_.length = None
        if dialect.name == "sqlite":
            table_name = table_name or f"in_{uuid.uuid4().hex}"
            temp_table = sa.Table(
                table_name,
                sa.MetaData(),
                sa.Column("v", type_),
                prefixes=["TEMPORARY"],
            )
            temp_table.create(connection)
            connection.info.setdefault(self._in_clause_temp_table_keys, []).append(
                table_name
            )
            connection.execute(sa.insert(temp_table), [{"v": x} for x in values])
            return temp_table
        cast_type = type_
        if isinstance(type_, sa.String):
            # CAST takes no collation; the column of the table gets it
            cast_type = type_.copy()
            cast_type.collation = None
            type_ = type_.copy()
            type_.collation = type_.collation or "DATABASE_DEFAULT"
        table_name = table_name or f"#in_{uuid.uuid4().hex}"
        temp_table = sa.Table(table_name, sa.MetaData(), sa.Column("v", type_))
        temp_table.create(connection)
        connection.info.setdefault(self._in_clause_temp_table_keys, []).append(
            table_name
        )
        bind_processor = type_.dialect_impl(dialect).bind_processor(dialect)
        if bind_processor is not None:
            values = [bind_processor(x) for x in values]
        values_json = sa.func.openjson(
            sa.bindparam(
                "in_values_json", json.dumps(values, default=str), type_=sa.UnicodeText
            )
        ).table_valued("value")
        connection.execute(
            sa.insert(temp_table).from_select(
                ["v"], sa.select(sa.cast(values_json.c.value, cast_type))
            )
        )
        return temp_table

    def _in_session_read_some(
        self,
        mapper: BaseSAMapper,
        session: Session,
        obj_ids: list[Hashable],
    ) -> tuple[list[Any], list[Hashable]]:
        """Read the rows with the given IDs in the session, in one statement.

        Raises:
            InvalidIdsError: A row does not exist.
        """
        id_column = mapper.get_row_id_column()
        rows: list[Any] = list(
            session.scalars(
                select(mapper.row_class).where(
                    self.get_in_clause(session, id_column, obj_ids)
                )
            )
        )
        row_ids = [mapper.get_row_id(x) for x in rows]
        SARepository._in_session_verify_retrieved_ids(mapper, obj_ids, row_ids)
        return rows, row_ids

    def _execute_sa(self, session: Session, execute_fn: Callable, kwargs: dict) -> Any:
        """Run execute_fn in the given session, or open a fresh UoW session."""
        if session:
            retval = execute_fn(session)
        else:
            with self.uow(**kwargs) as uow:
                assert isinstance(uow, SAUnitOfWork)
                retval = execute_fn(uow.session)
        return retval

    @staticmethod
    def _in_session_verify_retrieved_ids(
        mapper: BaseSAMapper,
        obj_ids: list[Hashable],
        row_ids: list[Hashable],
        table_name: str | None = None,
    ) -> None:
        """Raise InvalidIdsError if fewer rows were returned than requested."""
        n = len(obj_ids)
        if len(row_ids) < n:
            not_found_obj_ids = [x for x in obj_ids if x not in row_ids]
            not_found_obj_ids_str = ", ".join([f"{x}" for x in not_found_obj_ids])
            table_name = table_name or mapper.table_name
            if n == 1:
                raise exc.InvalidIdsError(
                    "3132db4e",
                    f"Table {table_name}: no row found for id {not_found_obj_ids_str}",
                )
            raise exc.InvalidIdsError(
                "35de72de",
                f"Table {table_name}: no rows found for ids {not_found_obj_ids_str}",
            )

    @staticmethod
    def _verify_duplicate_ids(
        model_class: type[Model], obj_ids: Iterable[Hashable]
    ) -> None:
        """Raise DuplicateIdsError if obj_ids contains duplicates."""
        if not isinstance(obj_ids, list) and not isinstance(obj_ids, set):
            obj_ids = list(obj_ids)
        seen = set()
        duplicate_ids = [
            x
            for x in obj_ids
            if x in seen or seen.add(x)  # type: ignore[func-returns-value]
        ]
        if not duplicate_ids:
            return
        duplicate_ids_str = ", ".join([str(x) for x in duplicate_ids])
        raise exc.DuplicateIdsError(
            "bba17339",
            f"Model {model_class.__name__}: object ids are not unique: {duplicate_ids_str}",
            ids=duplicate_ids,
        )

    @classmethod
    def create_sa_repository(
        cls,
        entities: list[Entity],
        connection_string: str | None = None,
        **kwargs: Any,
    ) -> "SARepository":
        """
        Create an SARepository and its database engine.

        When connection_string is None, an in-memory SQLite database will be created. When
        connection_string is provided, it will be used to create the engine. SQLite
        repositories retain their convenient automatic schema setup. Other databases
        are migration-managed by default; pass ``create_database_objects=True`` only
        for explicit bootstrap tooling.
        """
        # Parse arguments
        echo = kwargs.pop("echo", False)
        register_mappers = kwargs.pop("register_mappers", True)
        recreate_sqlite_file = kwargs.pop("recreate_sqlite_file", False)

        # Handle sqlite separately
        is_sqlite = (
            connection_string is None
            or make_url(connection_string).get_backend_name() == "sqlite"
        )
        create_database_objects = kwargs.pop("create_database_objects", is_sqlite)
        schema_names = {x.schema_name for x in entities if x.persistable}
        if is_sqlite:
            engine = cls._create_sqlite_engine(
                connection_string, schema_names, echo, recreate_sqlite_file
            )
        else:
            if connection_string is None:
                raise ValueError(
                    "connection_string must be provided for non-sqlite databases"
                )
            connect_args = kwargs.pop("connect_args", None)
            engine = cls._create_non_sqlite_engine(
                connection_string,
                schema_names,
                echo,
                create_database_objects,
                connect_args,
            )

        try:
            metadata_set = cls._get_repository_metadata(entities)

            # Create any non-existing database objects except schemas (done earlier), if allowed
            if create_database_objects:
                for metadata in metadata_set:
                    metadata.create_all(engine, checkfirst=True)

            # Create repository
            repository = cls(
                engine, entities=entities, register_mappers=register_mappers, **kwargs
            )
        except Exception:
            engine.dispose()
            raise

        return repository

    @staticmethod
    def _create_sqlite_engine(
        connection_string: str | None,
        schema_names: set[str | None],
        echo: bool,
        recreate_sqlite_file: bool,
    ) -> Engine:
        """Create a SQLite engine and attach its configured schemas."""
        sqlite_url = (
            make_url(connection_string) if connection_string is not None else None
        )
        sqlite_target = (
            None
            if sqlite_url is None or not sqlite_url.database
            else re.sub(".*sqlite:///", "", connection_string, flags=re.IGNORECASE)
        )
        if sqlite_target:
            sqlite_target_lower = sqlite_target.lower()
            is_memory_target = sqlite_target_lower == ":memory:" or (
                sqlite_target_lower.startswith("file:")
                and "mode=memory" in sqlite_target_lower
            )
        else:
            is_memory_target = True
            # Create random connection string for shared in-memory sqlite database,
            # so that multiple SARepository instances created in this way will not
            # share the same database. This is important e.g. for testing, where
            # multiple tests may create their own SARepository instances.
            sqlite_target = f"file:{uuid.uuid4()}?mode=memory&cache=shared&uri=true"
            sqlite_target_lower = sqlite_target.lower()
            connection_string = f"sqlite:///{sqlite_target}"

        sqlite_file: Path | None = None
        if is_memory_target:
            if sqlite_target_lower.startswith("file:"):
                # SQLAlchemy forwards URI parameters from the URL to sqlite3.
                if "uri=" not in sqlite_target_lower:
                    sqlite_target = f"{sqlite_target}&uri=true"
                    connection_string = f"sqlite:///{sqlite_target}"
        else:
            sqlite_file = Path(sqlite_target)
            if recreate_sqlite_file:
                # Remove existing file
                if sqlite_file.is_file():
                    sqlite_file.unlink()
            elif not sqlite_file.is_file():
                raise ValueError(
                    "Unable to derive file from connection string or file does not exist"
                )

        warnings.filterwarnings(
            "ignore",
            r"^Dialect sqlite\+pysqlite does not support updated rowcount.*",
            SAWarning,
        )
        assert connection_string is not None
        engine = sa.create_engine(connection_string, echo=echo)

        # Make sure foreign key constraints are enforced, which is not the default.
        @event.listens_for(engine, "connect")
        def set_sqlite_pragma(dbapi_connection: Any, connection_record: Any) -> None:
            """Set sqlite pragma."""
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        # Unique per repository so schemas in separate repositories do not collide
        # in SQLite's process-wide shared cache.
        memory_schema_namespace = uuid.uuid4().hex
        with engine.connect() as conn:
            for schema_name in schema_names:
                if not schema_name or schema_name == "main":
                    continue
                if is_memory_target:
                    attach_target = (
                        f"file:{schema_name}_{memory_schema_namespace}"
                        "?mode=memory&cache=shared&uri=true"
                    )
                else:
                    if len(schema_names) > 1:
                        valid_schema_names = [
                            name for name in schema_names if name is not None
                        ]
                        raise NotImplementedError(
                            "Multiple schemas: " + ", ".join(sorted(valid_schema_names))
                        )
                    assert sqlite_file is not None
                    attach_target = sqlite_file.as_posix()
                conn.execute(
                    sa.text(f"attach database '{attach_target}' as '{schema_name}';")
                )
        return engine

    @staticmethod
    def _create_non_sqlite_engine(
        connection_string: str,
        schema_names: set[str | None],
        echo: bool,
        create_database_objects: bool,
        connect_args: dict[str, Any] | None,
    ) -> Engine:
        """Create a non-SQLite engine and any requested database schemas."""
        engine = EngineFactory.create_engine(
            connection_string, echo, connect_args=connect_args
        )
        if create_database_objects:
            for schema_name in schema_names:
                if not schema_name:
                    continue
                with engine.connect() as conn:
                    if not conn.dialect.has_schema(conn, schema_name):
                        conn.execute(sa.schema.CreateSchema(schema_name))
                        conn.commit()
        return engine

    @staticmethod
    def _get_repository_metadata(entities: list[Entity]) -> set[sa.MetaData]:
        """Validate persistable entities and collect their SQLAlchemy metadata."""
        metadata_set: set[sa.MetaData] = set()
        for entity in entities:
            # Retrieve metadata
            if not entity.persistable:
                continue
            db_model_class = entity.db_model_class
            if not db_model_class:
                raise ValueError(
                    f"Entity {entity.name} is persistable but does not have a db_model_class"
                )
            metadata_set.add(cast(sa.MetaData, db_model_class.metadata))
        return metadata_set

    @classmethod
    def test_connection(
        cls,
        connection_string: str,
        **kwargs: Any,
    ) -> Exception | None:
        """
        Try to open a database connection; return None on success or the
        exception on failure.

        The engine is always disposed afterwards, so repeated probes do not
        leave pooled connections open.

        Args:
            connection_string: SQLAlchemy URL of the database to probe.
            **kwargs: Passed to the DBAPI ``connect()`` as ``connect_args``,
                e.g. a login ``timeout`` for pyodbc.

        Returns:
            None if a connection could be opened, otherwise the exception raised
            while creating the engine or connecting.
        """
        engine: Engine | None = None
        try:
            engine = sa.create_engine(connection_string, connect_args=kwargs)
            connection = engine.connect()
            connection.close()
            return None
        except Exception as exception:
            return exception
        finally:
            if engine is not None:
                engine.dispose()

    def _drop_in_clause_temp_tables(
        self, dbapi_connection: Any, connection_record: Any
    ) -> None:
        """Drop the temporary tables of get_in_clause when a connection returns to the pool.

        A temporary table lives as long as its connection, and a pooled connection is
        not reset when it is returned. A rollback does not always remove the tables
        either: on SQLite a table created before the transaction's first data change
        survives it, hence ``IF EXISTS``. A table that cannot be dropped is left to its
        connection: its name is unique.
        """
        table_names = connection_record.info.pop(self._in_clause_temp_table_keys, None)
        if not table_names or dbapi_connection is None:
            return
        try:
            cursor = dbapi_connection.cursor()
            for table_name in table_names:
                cursor.execute(f"DROP TABLE IF EXISTS {table_name}")
            cursor.close()
            dbapi_connection.commit()
        except Exception:  # pylint: disable=broad-exception-caught
            if self.logger is not None:
                self.logger.warning(
                    "Could not drop temporary tables %s", table_names, exc_info=True
                )
