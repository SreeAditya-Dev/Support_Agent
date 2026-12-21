"""Schema parity: every ORM-mapped column must exist in ``scripts/init_db.py``.

Phase 3 added ``model_calls.metadata_`` to the ORM without mirroring it in the
bootstrap script or a migration, so the live ticket-route path failed with
``column "metadata" of relation "model_calls" does not exist``. This test parses
the DDL strings in ``scripts/init_db.py`` (``CREATE TABLE`` bodies plus
``ALTER TABLE ... ADD COLUMN IF NOT EXISTS`` statements) and checks that each
mapped table and column is covered. No database is needed.
"""

from __future__ import annotations

import re
from pathlib import Path

from app.domain.models import Base

INIT_DB = (
    Path(__file__).resolve().parents[1] / "scripts" / "init_db.py"
)

_CREATE_TABLE = re.compile(r"^\s*CREATE TABLE IF NOT EXISTS\s+(\w+)\s*\(\s*$")
_ALTER_ADD = re.compile(
    r"ALTER TABLE\s+(\w+)\s+ADD COLUMN IF NOT EXISTS\s+(\w+)"
)
_COLUMN = re.compile(r"^\s+([a-z_][a-z0-9_]*)\s+\S")
_NON_COLUMN_STARTS = frozenset(
    {"check", "unique", "primary", "foreign", "constraint"}
)


def _columns_from_init_db(source: str) -> dict[str, set[str]]:
    tables: dict[str, set[str]] = {}
    current: str | None = None
    for line in source.splitlines():
        match = _CREATE_TABLE.match(line)
        if match:
            current = match.group(1)
            tables.setdefault(current, set())
            continue
        if current is not None:
            if line.strip() == ")" or line.strip().startswith('"""'):
                current = None
                continue
            column = _COLUMN.match(line)
            if column and column.group(1) not in _NON_COLUMN_STARTS:
                tables[current].add(column.group(1))

    for table, column in _ALTER_ADD.findall(source):
        tables.setdefault(table, set()).add(column)
    return tables


def test_init_db_mirrors_every_orm_table_and_column() -> None:
    mirrored = _columns_from_init_db(INIT_DB.read_text(encoding="utf-8"))
    missing: list[str] = []
    for table_name, table in sorted(Base.metadata.tables.items()):
        actual = mirrored.get(table_name)
        if actual is None:
            missing.append(f"{table_name} (whole table)")
            continue
        for column in sorted(table.columns, key=lambda c: c.name):
            if column.name not in actual:
                missing.append(f"{table_name}.{column.name}")
    assert not missing, f"columns mapped in the ORM but missing from init_db.py: {missing}"


def test_model_calls_metadata_has_a_migration() -> None:
    migration = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0011_model_calls_metadata.py"
    )
    assert migration.exists()
    text = migration.read_text(encoding="utf-8")
    assert "ALTER TABLE model_calls ADD COLUMN IF NOT EXISTS metadata" in text


def test_provider_tables_rls_policy_uses_app_org_id() -> None:
    """0010 keyed provider RLS on ``app.current_org_id``; requests set ``app.org_id``."""
    migration = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "0012_provider_config_rls.py"
    )
    assert migration.exists()
    text = migration.read_text(encoding="utf-8")
    for table in ("provider_credentials", "model_bindings"):
        assert f'"{table}"' in text
    assert "DROP POLICY IF EXISTS {table}_tenant_isolation ON {table}" in text
    assert "_USING = \"org_id = NULLIF(current_setting('app.org_id', true), '')::uuid\"" in text
    assert "FORCE ROW LEVEL SECURITY" in text
    assert "WITH CHECK" in text
