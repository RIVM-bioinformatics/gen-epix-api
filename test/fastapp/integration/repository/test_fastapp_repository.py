import os
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar, cast

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import declarative_base

from gen_epix.fastapp import exc
from gen_epix.fastapp.domain.entity import Entity
from gen_epix.fastapp.enum import CrudOperation, IsolationLevel
from gen_epix.fastapp.model import Model
from gen_epix.fastapp.repositories.dict.repository import DictRepository
from gen_epix.fastapp.repositories.sa.repository import SARepository
from gen_epix.fastapp.repositories.sa.unit_of_work import SAUnitOfWork
from gen_epix.fastapp.repository import BaseRepository
from gen_epix.filter import (
    CompositeFilter,
    LogicalOperator,
    NumberSetFilter,
    RangeFilter,
    StringSetFilter,
)

pytestmark = pytest.mark.integration

Base: Any = declarative_base()


class LifecycleRow(Base):
    """Represents a row in the repository lifecycle table."""

    __tablename__ = "repository_lifecycle"
    __table_args__: ClassVar[tuple[Any, ...]] = tuple()

    # A length: SQL Server cannot index VARCHAR(max), so it cannot be a primary key
    id = sa.Column(sa.String(64), primary_key=True, nullable=False)
    value = sa.Column(sa.Integer, nullable=False)


class LifecycleModel(Model):
    """Represents the model for the repository lifecycle table."""

    ENTITY: ClassVar[Entity] = Entity(
        persistable=True,
        id_field_name="id",
        table_name="repository_lifecycle",
    )

    id: str
    value: int


LifecycleModel.ENTITY.set_model_class(LifecycleModel)
LifecycleModel.ENTITY.set_db_model_class(LifecycleRow)


# The local SQL Server from docker-compose.sql.yml (`make start-db`), with the
# credentials test/conftest.py also uses. Its casedb database holds the test table.
DEFAULT_MSSQL_TEST_URL = (
    "mssql+pyodbc:///?odbc_connect=DRIVER={ODBC Driver 18 for SQL Server};"
    "SERVER=127.0.0.1,1433;DATABASE=casedb;UID=sa;PWD=Your_password123;"
    "TrustServerCertificate=yes"
)


def test_sql_session_belongs_to_worker() -> None:
    """Test that each worker gets its own SQL session."""
    engine = sa.create_engine("sqlite://")
    try:
        repository = SARepository(engine, register_mappers=False)

        def verify_worker_session(outer: SAUnitOfWork) -> None:
            with repository.uow() as worker, repository.uow() as nested:
                assert (
                    cast(SAUnitOfWork, nested).session
                    is cast(SAUnitOfWork, worker).session
                )
                assert cast(SAUnitOfWork, worker).session is not outer.session

        with repository.uow() as outer, ThreadPoolExecutor(1) as pool:
            pool.submit(verify_worker_session, cast(SAUnitOfWork, outer)).result(5)
    finally:
        engine.dispose()


def test_dict_reader_survives_concurrent_insert() -> None:
    """Test that the dictionary reader remains consistent during concurrent inserts."""
    repository = DictRepository([LifecycleModel.ENTITY], {LifecycleModel: {}})

    def insert(identifier: str) -> None:
        with repository.uow() as uow:
            repository.crud(
                uow,
                None,
                LifecycleModel,
                CrudOperation.CREATE_ONE,
                objs=LifecycleModel(id=identifier, value=1),
            )

    insert("a")
    insert("b")
    with repository.uow() as uow, ThreadPoolExecutor(1) as pool:
        rows = iter(repository.read_fields(uow, None, LifecycleModel, ["id"]))
        assert next(rows) == ("a",)
        pool.submit(insert, "c").result(5)
        assert list(rows) == [("b",)]


@pytest.fixture(name="mssql_url", scope="module")
def get_mssql_url() -> str:
    """Return the SQL Server URL, skipping the test if that server is unreachable.

    ``FASTAPP_MSSQL_TEST_URL`` overrides the local docker-compose SQL Server.
    """
    url = os.environ.get("FASTAPP_MSSQL_TEST_URL", DEFAULT_MSSQL_TEST_URL)
    if exception := SARepository.test_connection(url, timeout=2):
        pytest.skip(
            f"SQL Server is unreachable ({exception}); run `make start-db` "
            "or set FASTAPP_MSSQL_TEST_URL"
        )
    return url


def test_mssql_read_committed_uow(mssql_url: str) -> None:
    """Check the SQL Server isolation level on the active transaction."""
    engine = sa.create_engine(mssql_url)
    try:
        repository = SARepository(engine, register_mappers=False)
        with repository.uow(isolation_level=IsolationLevel.READ_COMMITTED) as uow:
            session = cast(SAUnitOfWork, uow).session
            actual_level = session.scalar(
                sa.text(
                    "SELECT transaction_isolation_level FROM sys.dm_exec_sessions "
                    "WHERE session_id = @@SPID"
                )
            )
            assert actual_level == 2
    finally:
        engine.dispose()


@pytest.mark.parametrize("repository_class", [DictRepository, SARepository])
def test_repository_lifecycle(
    repository_class: type[BaseRepository], tmp_path: Path
) -> None:
    """Test the full lifecycle of repository operations."""
    entities = [LifecycleModel.ENTITY]
    connection_string: str | None = None
    if repository_class is SARepository:
        sqlite_file = tmp_path / "repository_lifecycle.sqlite"
        connection_string = f"sqlite:///{sqlite_file.as_posix()}"
        repository = repository_class.create_repository(
            entities=entities,
            connection_string=connection_string,
            recreate_sqlite_file=True,
        )
    else:
        repository = repository_class.create_repository(entities=entities)

    with repository.uow() as uow:
        created_ids = repository.crud(
            uow,
            "user",
            LifecycleModel,
            CrudOperation.CREATE_SOME,
            objs=[
                LifecycleModel(id="one", value=1),
                LifecycleModel(id="two", value=2),
            ],
            return_id=True,
        )
        assert created_ids == ["one", "two"]

        duplicate_updates = [
            LifecycleModel(id="one", value=10),
            LifecycleModel(id="one", value=11),
        ]
        with pytest.raises(exc.DuplicateIdsError):
            repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.UPDATE_SOME,
                objs=duplicate_updates,
            )

        read_objs = repository.crud(
            uow,
            "user",
            LifecycleModel,
            CrudOperation.READ_SOME,
            obj_ids=["two", "one"],
        )
        assert [obj.id for obj in read_objs] == ["two", "one"]

        updated_obj = repository.crud(
            uow,
            "user",
            LifecycleModel,
            CrudOperation.UPDATE_ONE,
            objs=LifecycleModel(id="one", value=10),
        )
        assert updated_obj.value == 10

        upserted_objs = repository.crud(
            uow,
            "user",
            LifecycleModel,
            CrudOperation.UPSERT_SOME,
            objs=[
                LifecycleModel(id="one", value=11),
                LifecycleModel(id="three", value=3),
            ],
        )
        assert [(obj.id, obj.value) for obj in upserted_objs] == [
            ("one", 11),
            ("three", 3),
        ]

        assert (
            len(
                repository.crud(
                    uow,
                    "user",
                    LifecycleModel,
                    CrudOperation.READ_ALL,
                    offset=1,
                )
            )
            == 2
        )
        assert repository.crud(
            uow,
            "user",
            LifecycleModel,
            CrudOperation.EXISTS_SOME,
            obj_ids=["one", "missing"],
        ) == [True, False]
        assert (
            repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.DELETE_ONE,
                obj_ids="two",
            )
            == "two"
        )
        assert set(
            repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.DELETE_ALL,
                return_id=True,
            )
        ) == {"one", "three"}

    with repository.uow() as uow:
        assert (
            repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.READ_ALL,
            )
            == []
        )

    if repository_class is SARepository:
        assert connection_string is not None
        repository._engine.dispose()  # type: ignore[attr-defined]  # pylint: disable=protected-access
        repository_class.clear_repository_content(
            entities=entities, connection_string=connection_string
        )
        engine = sa.create_engine(connection_string)
        try:
            assert "repository_lifecycle" not in sa.inspect(engine).get_table_names()
        finally:
            engine.dispose()
    else:
        repository_class.clear_repository_content(entities=entities)


DeleteAllRepositoryFactory = Callable[..., BaseRepository]


@pytest.fixture(name="create_delete_all_repository", params=["dict", "sqlite", "mssql"])
def get_create_delete_all_repository(
    request: pytest.FixtureRequest, tmp_path: Path
) -> Iterator[DeleteAllRepositoryFactory]:
    """Return a factory for a repository holding rows id0..id<n_rows - 1>.

    The row with id ``id<i>`` has value ``i``. The ``mssql`` backend creates the
    table in the SQL Server of ``mssql_url`` and drops it again afterwards, and
    is skipped when that server is unreachable.
    """
    backend: str = request.param
    entities = [LifecycleModel.ENTITY]
    mssql_url: str | None = (
        request.getfixturevalue("mssql_url") if backend == "mssql" else None
    )
    table = cast(sa.Table, LifecycleRow.__table__)

    def drop_mssql_table() -> None:
        # Only this test's table: clear_repository_content drops every table in
        # the schema, i.e. the whole casedb database
        engine = sa.create_engine(cast(str, mssql_url))
        try:
            table.drop(engine, checkfirst=True)
        finally:
            engine.dispose()

    repositories: list[BaseRepository] = []

    def create(n_rows: int, **kwargs: Any) -> BaseRepository:
        repository: BaseRepository
        if backend == "dict":
            repository = DictRepository.create_repository(entities=entities)
        elif backend == "sqlite":
            sqlite_file = tmp_path / "repository_delete_all.sqlite"
            repository = SARepository.create_repository(
                entities=entities,
                connection_string=f"sqlite:///{sqlite_file.as_posix()}",
                recreate_sqlite_file=True,
                **kwargs,
            )
        else:
            drop_mssql_table()
            repository = SARepository.create_repository(
                entities=entities,
                connection_string=mssql_url,
                create_database_objects=True,
                **kwargs,
            )
        repositories.append(repository)
        with repository.uow() as uow:
            repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.CREATE_SOME,
                objs=[LifecycleModel(id=f"id{i}", value=i) for i in range(n_rows)],
            )
        return repository

    create.backend = backend  # type: ignore[attr-defined]
    try:
        yield create
    finally:
        for repository in repositories:
            if isinstance(repository, SARepository):
                repository._engine.dispose()  # pylint: disable=protected-access
        if backend == "mssql":
            drop_mssql_table()


def _delete_all(repository: BaseRepository, **kwargs: Any) -> Any:
    with repository.uow() as uow:
        return repository.crud(
            uow, "user", LifecycleModel, CrudOperation.DELETE_ALL, **kwargs
        )


def _read_ids(repository: BaseRepository) -> set[str]:
    with repository.uow() as uow:
        return {
            obj.id
            for obj in repository.crud(
                uow, "user", LifecycleModel, CrudOperation.READ_ALL
            )
        }


def test_delete_all_in_batches_returns_ids(
    create_delete_all_repository: DeleteAllRepositoryFactory,
) -> None:
    """Delete in limited batches with the same ids and results in all backends."""
    repository = create_delete_all_repository(5)

    # A limited batch deletes at most limit rows and returns their ids
    batch_ids = _delete_all(repository, limit=2, return_id=True)
    assert len(batch_ids) == 2
    assert _read_ids(repository) == {f"id{i}" for i in range(5)} - set(batch_ids)
    # Without return_id nothing is returned
    assert _delete_all(repository, limit=1) is None
    assert len(_read_ids(repository)) == 2
    # Without limit everything left is deleted
    assert len(_delete_all(repository, return_id=True)) == 2
    assert _read_ids(repository) == set()
    # Nothing left
    assert _delete_all(repository, limit=3, return_id=True) == []


@pytest.mark.parametrize("python_side", [False, True], ids=["sql", "python"])
def test_delete_all_with_filter_deletes_only_matching_rows(
    create_delete_all_repository: DeleteAllRepositoryFactory, python_side: bool
) -> None:
    """A filtered delete, repository- or Python-side, deletes only matching rows."""
    repository = create_delete_all_repository(10)
    value_filter = RangeFilter(key="value", lower_bound=4)
    filter_kwargs = (
        {"obj_filter": value_filter} if python_side else {"filter": value_filter}
    )
    matching_ids = {f"id{i}" for i in range(4, 10)}

    batch_ids = _delete_all(repository, limit=2, return_id=True, **filter_kwargs)
    assert len(batch_ids) == 2
    assert set(batch_ids) <= matching_ids
    rest_ids = _delete_all(repository, return_id=True, **filter_kwargs)
    assert set(batch_ids) | set(rest_ids) == matching_ids
    assert len(rest_ids) == 4
    assert _read_ids(repository) == {f"id{i}" for i in range(4)}


@pytest.mark.parametrize("python_side", [False, True], ids=["sql", "python"])
def test_sa_delete_all_with_filter_stays_below_parameter_limit(
    create_delete_all_repository: DeleteAllRepositoryFactory, python_side: bool
) -> None:
    """A filtered delete_all of more rows than SQL Server's 2100-parameter limit.

    LSP-4284. The SQL-side filter is the DELETE's own WHERE clause: one statement
    whose parameters do not depend on the number of rows. The Python-side filter
    deletes the selected ids in one statement, through a temporary table on SQL
    Server (LSP-4404).
    """
    if create_delete_all_repository.backend == "dict":  # type: ignore[attr-defined]
        pytest.skip("Parameter limits only apply to SQL repositories")
    n_rows = 2500
    n_kept = 10
    max_parameters = 1000
    repository = create_delete_all_repository(
        n_rows, max_parameter_batch_size=max_parameters
    )
    value_filter = RangeFilter(key="value", lower_bound=n_kept)
    filter_kwargs = (
        {"obj_filter": value_filter} if python_side else {"filter": value_filter}
    )
    delete_parameter_counts: list[int] = []

    def count_delete_parameters(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        if statement.lstrip().upper().startswith("DELETE"):
            delete_parameter_counts.append(len(parameters))

    engine = repository._engine  # type: ignore[attr-defined]  # pylint: disable=protected-access
    sa.event.listen(engine, "before_cursor_execute", count_delete_parameters)
    try:
        deleted_ids = _delete_all(repository, return_id=True, **filter_kwargs)
    finally:
        sa.event.remove(engine, "before_cursor_execute", count_delete_parameters)

    assert set(deleted_ids) == {f"id{i}" for i in range(n_kept, n_rows)}
    assert _read_ids(repository) == {f"id{i}" for i in range(n_kept)}
    if python_side:
        assert len(delete_parameter_counts) == 1
        if create_delete_all_repository.backend == "mssql":  # type: ignore[attr-defined]
            assert delete_parameter_counts == [0]
    else:
        assert delete_parameter_counts == [1]


def _count_in_temp_tables(repository: BaseRepository) -> int:
    """Count the temporary tables of get_in_clause on SQL Server or SQLite.

    On SQLite a temporary table belongs to one connection: the tests use one at a
    time, so the pool holds just that one.
    """
    engine = repository._engine  # type: ignore[attr-defined]  # pylint: disable=protected-access
    query = (
        "SELECT COUNT(*) FROM sqlite_temp_master WHERE name LIKE 'in\\_%' ESCAPE '\\'"
        if engine.dialect.name == "sqlite"
        else "SELECT COUNT(*) FROM tempdb.sys.tables WHERE name LIKE '#in[_]%'"
    )
    with engine.connect() as connection:
        return cast(int, connection.execute(sa.text(query)).scalar())


def test_crud_over_more_ids_than_sql_server_parameter_limit(
    create_delete_all_repository: DeleteAllRepositoryFactory,
) -> None:
    """Every CRUD operation over more IDs than SQL Server's 2100-parameter limit.

    LSP-4404. On SQL Server and SQLite, an IN over more values than
    max_parameter_batch_size compares with a temporary table, in any position of a
    filter, and the table is dropped when its connection returns to the pool. The
    results are the same in all backends.
    """
    n_rows = 2500
    repository = create_delete_all_repository(n_rows)
    backend = create_delete_all_repository.backend  # type: ignore[attr-defined]
    all_ids = [f"id{i}" for i in range(n_rows)]
    set_ids = frozenset(all_ids[:2200])
    id_filter = StringSetFilter(key="id", members=set_ids)
    parameter_counts: list[int] = []

    def count_parameters(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        rows = parameters if executemany else [parameters]
        parameter_counts.extend(len(x) for x in rows)

    engine = getattr(repository, "_engine", None)
    if engine is not None:
        sa.event.listen(engine, "before_cursor_execute", count_parameters)

    def crud(operation: CrudOperation, **kwargs: Any) -> Any:
        with repository.uow() as uow:
            return repository.crud(uow, "user", LifecycleModel, operation, **kwargs)

    try:
        read = crud(CrudOperation.READ_SOME, obj_ids=all_ids[::-1])
        assert [x.id for x in read] == all_ids[::-1]
        assert {x.id for x in crud(CrudOperation.READ_ALL, filter=id_filter)} == set(
            set_ids
        )
        inverted = StringSetFilter(key="id", members=set_ids, invert=True)
        assert {x.id for x in crud(CrudOperation.READ_ALL, filter=inverted)} == set(
            all_ids[2200:]
        )
        or_filter = CompositeFilter(
            filters=[id_filter, RangeFilter(key="value", lower_bound=2400)],
            operator=LogicalOperator.OR,
        )
        assert len(crud(CrudOperation.READ_ALL, filter=or_filter)) == 2300
        # Without offset: SQL Server needs an ORDER BY for an OFFSET
        assert len(crud(CrudOperation.READ_ALL, filter=or_filter, limit=10)) == 10
        with repository.uow() as uow:
            fields = list(
                repository.read_fields(uow, None, LifecycleModel, ["id"], id_filter)
            )
        assert len(fields) == 2200
        exists = crud(CrudOperation.EXISTS_SOME, obj_ids=all_ids + ["missing"])
        assert exists == [True] * n_rows + [False]
        crud(
            CrudOperation.UPDATE_SOME,
            objs=[LifecycleModel(id=x, value=-1) for x in all_ids],
        )
        upserted = crud(
            CrudOperation.UPSERT_SOME,
            objs=[LifecycleModel(id=x, value=-2) for x in all_ids + ["new"]],
        )
        assert {x.value for x in upserted} == {-2}
        crud(CrudOperation.DELETE_SOME, obj_ids=all_ids[:2200])
        assert crud(
            CrudOperation.DELETE_ALL,
            filter=StringSetFilter(key="id", members=frozenset(all_ids[2200:])),
            return_id=True,
        )
        assert _read_ids(repository) == {"new"}
        # The temporary table is also dropped after a rollback
        with pytest.raises(RuntimeError), repository.uow() as uow:
            repository.crud(
                uow, "user", LifecycleModel, CrudOperation.READ_ALL, filter=id_filter
            )
            raise RuntimeError("roll back")
    finally:
        if engine is not None:
            sa.event.remove(engine, "before_cursor_execute", count_parameters)

    if backend != "dict":
        assert max(parameter_counts) <= 2100
        assert _count_in_temp_tables(repository) == 0


def test_statement_wide_parameter_budget_uses_largest_sets_and_pagination(
    create_delete_all_repository: DeleteAllRepositoryFactory,
) -> None:
    """Budget all set filters, scalar filters, and pagination as one statement."""
    repository = create_delete_all_repository(12, max_parameter_batch_size=10)
    backend = create_delete_all_repository.backend  # type: ignore[attr-defined]
    filter_ = CompositeFilter(
        filters=[
            StringSetFilter(key="id", members=frozenset(f"id{i}" for i in range(8))),
            NumberSetFilter(key="value", members=frozenset(range(6))),
            StringSetFilter(key="id", members=frozenset(f"id{i}" for i in range(6))),
            RangeFilter(key="value", lower_bound=1),
        ],
        operator=LogicalOperator.AND,
    )
    parameter_counts: list[int] = []

    def count_select_parameters(
        conn: Any,
        cursor: Any,
        statement: str,
        parameters: Any,
        context: Any,
        executemany: bool,
    ) -> None:
        del conn, cursor, context, executemany
        if statement.lstrip().upper().startswith("SELECT"):
            parameter_counts.append(len(parameters))

    engine = getattr(repository, "_engine", None)
    if engine is not None:
        sa.event.listen(engine, "before_cursor_execute", count_select_parameters)

    try:
        with repository.uow() as uow:
            matching = repository.crud(
                uow, "user", LifecycleModel, CrudOperation.READ_ALL, filter=filter_
            )
            paginated = repository.crud(
                uow,
                "user",
                LifecycleModel,
                CrudOperation.READ_ALL,
                filter=filter_,
                limit=2,
                # SQL Server requires ORDER BY for OFFSET, which read_all does not expose.
                offset=0 if backend == "mssql" else 1,
            )
    finally:
        if engine is not None:
            sa.event.remove(engine, "before_cursor_execute", count_select_parameters)

    matching_ids = {row.id for row in matching}
    expected_ids = {f"id{i}" for i in range(1, 6)}
    assert matching_ids == expected_ids
    assert len(paginated) == 2
    assert {row.id for row in paginated} <= expected_ids
    if backend != "dict":
        expected_parameter_counts = [7, 7] if backend == "mssql" else [7, 9]
        assert sorted(parameter_counts) == expected_parameter_counts
        assert _count_in_temp_tables(repository) == 0


def test_set_filter_over_parameter_limit_matches_as_plain_in(
    create_delete_all_repository: DeleteAllRepositoryFactory,
) -> None:
    """A set filter through a temporary table matches the rows a plain IN would.

    LSP-4404. A string longer than the column is not truncated to a value that a
    row has, and a fractional number compared with an integer column matches
    nothing instead of failing. For IN, NOT IN and DELETE, in all backends.
    """
    n_rows = 2500
    repository = create_delete_all_repository(n_rows)
    backend = create_delete_all_repository.backend  # type: ignore[attr-defined]
    all_ids = [f"id{i}" for i in range(n_rows)]
    long_id = "x" * 64  # the length of the id column

    def crud(operation: CrudOperation, **kwargs: Any) -> Any:
        with repository.uow() as uow:
            return repository.crud(uow, "user", LifecycleModel, operation, **kwargs)

    def read_ids(filter_: Any) -> set[str]:
        return {x.id for x in crud(CrudOperation.READ_ALL, filter=filter_)}

    crud(CrudOperation.CREATE_ONE, objs=LifecycleModel(id=long_id, value=-1))
    id_members = frozenset(all_ids[:2200]) | {long_id + "y"}
    value_members = frozenset(range(2200)) | {x + 0.5 for x in range(-1, 2200)}

    assert read_ids(StringSetFilter(key="id", members=id_members)) == set(
        all_ids[:2200]
    )
    assert read_ids(StringSetFilter(key="id", members=id_members, invert=True)) == set(
        all_ids[2200:]
    ) | {long_id}
    assert read_ids(NumberSetFilter(key="value", members=value_members)) == set(
        all_ids[:2200]
    )
    assert read_ids(
        NumberSetFilter(key="value", members=value_members, invert=True)
    ) == set(all_ids[2200:]) | {long_id}
    deleted_ids = crud(
        CrudOperation.DELETE_ALL,
        filter=StringSetFilter(key="id", members=id_members),
        return_id=True,
    )
    assert set(deleted_ids) == set(all_ids[:2200])
    assert _read_ids(repository) == set(all_ids[2200:]) | {long_id}
    if backend != "dict":
        assert _count_in_temp_tables(repository) == 0
