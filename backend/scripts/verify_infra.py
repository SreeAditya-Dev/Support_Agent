"""Prove Postgres (+pgvector) and Redis actually work, end to end.

Checks, in order:
  1. Connection + server version + driver + pooling mode
  2. Extensions present (vector, pg_trgm)
  3. A real pgvector round-trip: insert 3 vectors, run a cosine-distance query,
     confirm the nearest neighbour is the expected row
  4. Redis PING / SET / GET / TTL / latency

    backend\\.venv\\Scripts\\python.exe backend\\scripts\\verify_infra.py
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import text  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import get_engine, is_pooled_endpoint, normalize_url  # noqa: E402
from app.core.redis import ping_redis  # noqa: E402

FAIL = "FAIL"
OK = "OK  "


def line(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  {OK if ok else FAIL} {label}" + (f" - {detail}" if detail else ""))
    return ok


async def check_postgres() -> bool:
    url = normalize_url(get_settings().database_url)
    print("postgres")
    print(f"  target : {url.host}/{url.database}")
    print(f"  driver : {url.drivername}  pooled={is_pooled_endpoint(url)}")
    print(f"  params : {dict(url.query)}")

    results: list[bool] = []
    engine = get_engine()
    try:
        started = time.perf_counter()
        # One transaction for the whole probe. Temp tables use ON COMMIT DROP, so
        # committing here leaves nothing behind.
        async with engine.begin() as connection:
            connect_ms = round((time.perf_counter() - started) * 1000, 1)
            results.append(line("connect", True, f"{connect_ms} ms"))

            version = (await connection.execute(text("SELECT version()"))).scalar_one()
            results.append(line("server", True, str(version).split(" on ")[0]))

            current = (
                await connection.execute(text("SELECT current_database(), current_user"))
            ).one()
            results.append(line("database/user", True, f"{current[0]} / {current[1]}"))

            extensions = dict(
                (
                    await connection.execute(
                        text(
                            "SELECT extname, extversion FROM pg_extension "
                            "WHERE extname IN ('vector', 'pg_trgm')"
                        )
                    )
                ).all()
            )
            results.append(
                line(
                    "pgvector extension",
                    "vector" in extensions,
                    f"v{extensions.get('vector', 'missing')}",
                )
            )
            results.append(
                line(
                    "pg_trgm extension",
                    "pg_trgm" in extensions,
                    f"v{extensions.get('pg_trgm', 'missing')}",
                )
            )

            if "vector" not in extensions:
                return False

            # ---- live pgvector round-trip in a temp table dropped on commit ----
            await connection.execute(
                text(
                    "CREATE TEMP TABLE _vec_probe "
                    "(id int PRIMARY KEY, label text, embedding vector(3)) "
                    "ON COMMIT DROP"
                )
            )
            await connection.execute(
                text(
                    "INSERT INTO _vec_probe (id, label, embedding) VALUES "
                    "(1, 'x-axis',    '[1,0,0]'), "
                    "(2, 'y-axis',    '[0,1,0]'), "
                    "(3, 'near-x',    '[0.98,0.19,0.0]')"
                )
            )
            nearest = (
                await connection.execute(
                    text(
                        "SELECT label FROM _vec_probe "
                        "ORDER BY embedding <=> '[1,0,0]' LIMIT 1"
                    )
                )
            ).scalar_one()
            distance = (
                await connection.execute(
                    text("SELECT embedding <=> '[1,0,0]' FROM _vec_probe WHERE id = 1")
                )
            ).scalar_one()
            results.append(
                line("cosine search", nearest == "x-axis", f"nearest={nearest} d={distance}")
            )

            # ---- what the bootstrap script would have created ----
            tables = {
                row[0]
                for row in (
                    await connection.execute(
                        text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                    )
                ).all()
            }
            expected = {"organizations", "tickets", "kb_chunks"}
            found = expected & tables
            results.append(
                line(
                    "schema tables",
                    found == expected,
                    f"{len(found)}/{len(expected)} of {sorted(expected)}"
                    + ("" if found == expected else " (run scripts/init_db.py)"),
                )
            )

            hnsw = (
                await connection.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename = 'kb_chunks' AND indexdef ILIKE '%hnsw%'"
                    )
                )
            ).scalar_one_or_none()
            results.append(
                line("hnsw index on kb_chunks", hnsw is not None, hnsw or "run scripts/init_db.py")
            )
    except Exception as exc:  # noqa: BLE001
        results.append(line("postgres", False, f"{type(exc).__name__}: {exc}"))
    finally:
        await engine.dispose()

    return all(results)


async def check_redis() -> bool:
    print()
    print("redis")
    results: list[bool] = []

    started = time.perf_counter()
    probe = await ping_redis()
    elapsed = round((time.perf_counter() - started) * 1000, 1)

    if not probe["ok"]:
        return line("connect", False, str(probe.get("error")))

    results.append(line("connect", True, f"{probe['latency_ms']} ms (probe {elapsed} ms)"))
    results.append(line("server", True, f"redis {probe['version']} ({probe['mode']})"))

    from app.core.redis import cache_delete, cache_get_json, cache_set_json, get_redis

    key = "td:probe:verify"
    try:
        await cache_set_json(key, {"ok": True, "ts": time.time()}, ttl_seconds=30)
        value = await cache_get_json(key)
        results.append(line("set/get json", bool(value and value.get("ok"))))

        ttl = await get_redis().ttl(key)
        results.append(line("ttl applied", 0 < int(ttl) <= 30, f"{ttl}s"))

        deleted = await cache_delete(key)
        results.append(line("delete", deleted == 1))
    except Exception as exc:  # noqa: BLE001
        results.append(line("cache round-trip", False, f"{type(exc).__name__}: {exc}"))
    finally:
        from app.core.redis import close_redis

        await close_redis()

    return all(results)


async def main() -> int:
    print("=" * 62)
    print("TriageDesk infrastructure verification")
    print("=" * 62)
    print()

    postgres_ok = await check_postgres()
    redis_ok = await check_redis()

    print()
    print("=" * 62)
    if postgres_ok and redis_ok:
        print("INFRA_OK - postgres, pgvector, and redis are all usable")
        return 0
    print(f"INFRA_FAIL - postgres={postgres_ok} redis={redis_ok}")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
