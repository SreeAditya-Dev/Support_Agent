#!/usr/bin/env python
"""Add more knowledge articles to an existing org, embedded by the org's own binding.

Unlike seed_demo.py this never deletes anything and is safe to re-run: the ingestion
service is idempotent on the content hash, so articles already present are skipped.
Embeddings come from the org's database embedding binding (a live key costs a little).

Usage (from backend/):
    python scripts/seed_kb_more.py --dry-run
    python scripts/seed_kb_more.py                    # org slug acme-cloud
    python scripts/seed_kb_more.py --org-slug other

Runs as the database owner (like seed_demo.py), so it is not scoped by RLS.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kb_more_articles import ARTICLES  # noqa: E402
from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import build_engine, normalize_url  # noqa: E402
from app.domain.models import KbDocument, Organization  # noqa: E402
from app.services import ingestion  # noqa: E402


async def seed(org_slug: str, dry_run: bool) -> int:
    engine = build_engine(normalize_url(get_settings().database_url))
    added = skipped = failed = 0
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            org = (
                await session.execute(select(Organization).where(Organization.slug == org_slug))
            ).scalar_one_or_none()
            if org is None:
                print(f"No organization with slug {org_slug!r}.")
                return 1
            before = len(
                list((await session.execute(select(KbDocument.id).where(KbDocument.org_id == org.id))).all())
            )
            print(f"{org.slug}: {before} document(s) now, {len(ARTICLES)} article(s) to add")
            if dry_run:
                for article in ARTICLES:
                    print("  -", article["title"])
                return 0

            for article in ARTICLES:
                try:
                    result = await ingestion.ingest_text(
                        session,
                        org_id=org.id,
                        title=article["title"],
                        content=article["content"],
                        source_type=ingestion.KbSourceType.markdown,
                        product=article["product"],
                        version="1.0",
                    )
                    await session.commit()
                except Exception as exc:  # noqa: BLE001 - keep going, report at the end
                    await session.rollback()
                    failed += 1
                    print(f"  FAILED {article['title']}: {type(exc).__name__}: {exc}")
                    continue
                if result.reused:
                    skipped += 1
                    print(f"  skip   {article['title']} (already there)")
                else:
                    added += 1
                    print(f"  added  {article['title']} ({result.chunk_count} chunks, {result.embedding_model})")
    finally:
        await engine.dispose()

    print(f"done: {added} added, {skipped} already present, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org-slug", default="acme-cloud")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(seed(args.org_slug, args.dry_run)))
