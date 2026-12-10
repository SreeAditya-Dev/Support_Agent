# ADR 0002: Neon Postgres + pgvector

## Status

Accepted

## Context

The data layer must store relational data (tickets, users, orgs), vector
embeddings (KB chunks, ticket embeddings), and full-text search (hybrid
retrieval). Options considered:

- **Dedicated vector DB (Qdrant / Weaviate / Pinecone)**: excellent vector
  search, but a second store means eventual consistency between relational and
  vector data, no transactions spanning both, and no full-text search without
  yet another store.
- **Postgres + pgvector (self-hosted)**: one store for relational + vectors +
  FTS, ACID transactions, RLS, mature ecosystem. Requires self-hosting
  (upgrades, backups, PITR).
- **Neon Postgres + pgvector (managed)**: same Postgres capabilities plus
  branching (branch-per-PR parity), point-in-time restore, scale-to-zero, and a
  $0 dev tier. Vendor lock-in is mitigated by `pg_dump` portability and the
  retained self-host Compose profile.

## Decision

Use **Neon Postgres** with `pgvector` and `pg_trgm` as the default managed
database. Retain a self-host Compose profile (`compose.selfhost.yml`) with
`pgvector/pgvector:pg17` so air-gapped / offline installs remain possible.

## Consequences

- **Positive**: One store for everything; hybrid retrieval (vector + BM25 → RRF)
  in a single query; tenant isolation via `org_id` + RLS; ephemeral Neon branches
  for CI; PITR (6 h Free window, 7–30 days paid); scale-to-zero for non-prod.
- **Negative**: Managed-DB dependency; cold starts on scale-to-zero (a few
  hundred ms); free tier limited to 1 GB storage / 100 CU-hours / 5 GB egress
  (demo/eval only). Production assumes a paid Neon Launch plan (~$15–22/mo).
- **Connection handling**: Use the direct (non-`-pooler`) connection string for
  Alembic migrations and `CREATE INDEX CONCURRENTLY`; use the pooled URL at
  runtime. RLS uses `SET LOCAL app.org_id` within a transaction because the
  pooler does not preserve plain `SET` session state.

## Alternatives considered

- Self-host Postgres only (rejected for default: adds ops time; retained as
  profile)
- Dedicated vector DB (rejected: consistency and FTS gaps)
