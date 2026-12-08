"""Alembic environment (async, asyncpg).

The URL is resolved at runtime: `DATABASE_URL_DIRECT` when set, otherwise
`DATABASE_URL` with the Neon `-pooler` suffix stripped. Migrations must not run
through PgBouncer's transaction pool — `CREATE INDEX CONCURRENTLY` and DDL in
general need a session-mode connection.
"""

from __future__ import annotations

import asyncio
import sys
from logging.config import fileConfig
from pathlib import Path

from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

# `alembic/` is also this repo's local directory, so ruff files the package as
# first-party and wants it below the third-party SQLAlchemy imports.
from alembic import context

# Make `app` importable when alembic is invoked from a different cwd.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.db import migration_url  # noqa: E402
from app.domain.models import Base  # noqa: E402

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    return migration_url().render_as_string(hide_password=False)


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    # Build the config section in memory instead of `set_main_option` so the
    # password never goes through ConfigParser interpolation (`%` in a password
    # would break) and is never logged.
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
