"""Alembic environment for omopdb."""

# Pylint flags the standard per-app Alembic runner; each app binds its own metadata.
# pylint: disable=duplicate-code

from __future__ import annotations

import os

import sqlalchemy as sa
from alembic import context
from sqlalchemy import engine_from_config, pool

from gen_epix.omopdb.repositories.sa_alembic.metadata import target_metadata

# Alembic dynamically proxies EnvironmentContext members onto this module.
config = context.config
_get_x_argument = context.get_x_argument
_configure = context.configure
_begin_transaction = context.begin_transaction
_run_migrations = context.run_migrations
_is_offline_mode = context.is_offline_mode


def _configure_url() -> None:
    """Set Alembic's connection URL from CLI or environment configuration.

    Raises:
        ValueError: If neither source provides a URL.
    """
    url = _get_x_argument(as_dictionary=True).get("url") or os.getenv("ALEMBIC_URL")
    if not url:
        raise ValueError("Provide the database URL with -x url=... or ALEMBIC_URL")
    config.set_main_option("sqlalchemy.url", url)


def run_migrations_offline() -> None:
    """Run migrations using a configured URL without a live connection."""
    _configure_url()
    _configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        include_schemas=True,
        compare_type=True,
        compare_server_default=False,
        version_table_schema="alembic",
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with _begin_transaction():
        _run_migrations()


def run_migrations_online() -> None:
    """Run migrations through a live SQLAlchemy connection."""
    _configure_url()
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        if connection.dialect.name == "mssql":
            connection.execute(
                sa.text("IF SCHEMA_ID('alembic') IS NULL EXEC('CREATE SCHEMA alembic')")
            )
            connection.commit()
        _configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            compare_type=True,
            compare_server_default=False,
            version_table_schema="alembic",
        )
        with _begin_transaction():
            _run_migrations()


if _is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
