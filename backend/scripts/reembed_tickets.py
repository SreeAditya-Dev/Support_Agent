#!/usr/bin/env python
"""Re-embed tickets whose stored vector is from a different embedding model.

Duplicate detection only compares tickets embedded by the *current* model, so after
switching models (e.g. Nemotron -> Mistral) older tickets drop out of "related tickets"
until they are re-embedded. The app does that lazily, one ticket at a time, when it is
opened; this script does it up front.

Uses the same helper as the app (`dedupe._ensure_ticket_embedding`), so PII redaction,
the `embedding_model` stamp and the `model_calls` cost ledger all behave identically.

Usage (from backend/):
    python scripts/reembed_tickets.py --org-slug acme-cloud --dry-run
    python scripts/reembed_tickets.py --org-slug acme-cloud
    python scripts/reembed_tickets.py            # every org

Runs as the database owner (like seed_demo.py), so it is not scoped by RLS.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.db import build_engine, normalize_url  # noqa: E402
from app.domain.models import Organization, Ticket  # noqa: E402
from app.services.dedupe import _current_embedding_model, _ensure_ticket_embedding  # noqa: E402


async def reembed(org_slug: str | None, dry_run: bool) -> int:
    engine = build_engine(normalize_url(get_settings().database_url))
    done = failed = 0
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            query = select(Organization)
            if org_slug:
                query = query.where(Organization.slug == org_slug)
            orgs = list((await session.execute(query)).scalars())
            if not orgs:
                print(f"No organization matches {org_slug!r}.")
                return 1

            for org in orgs:
                model = await _current_embedding_model(session, org.id)
                tickets = list(
                    (
                        await session.execute(
                            select(Ticket).where(
                                Ticket.org_id == org.id,
                                Ticket.embedding_model.is_distinct_from(model),
                            )
                        )
                    ).scalars()
                )
                print(f"{org.slug}: {len(tickets)} ticket(s) not embedded by {model}")
                if dry_run or not tickets:
                    continue
                for ticket in tickets:
                    try:
                        await _ensure_ticket_embedding(
                            session, ticket, org_id=org.id, ticket_id=ticket.id, model=model
                        )
                        await session.commit()
                        done += 1
                    except Exception as exc:  # noqa: BLE001 - keep going, report at the end
                        await session.rollback()
                        failed += 1
                        print(f"  ticket {ticket.id}: {type(exc).__name__}: {exc}")
    finally:
        await engine.dispose()

    if not dry_run:
        print(f"Re-embedded {done}, failed {failed}.")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--org-slug", help="only this organization (default: all)")
    parser.add_argument("--dry-run", action="store_true", help="count, change nothing")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(reembed(args.org_slug, args.dry_run)))
