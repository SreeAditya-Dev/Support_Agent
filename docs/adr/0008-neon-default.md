# ADR 0008: Neon as default managed Postgres

## Status

Accepted

## Context

The default database path connects the app to a managed Neon Postgres instance
via `DATABASE_URL`. A self-host Compose profile is retained for air-gapped
installs. Options considered for the managed/default path:

- **Neon (default)**: managed Postgres with branching, PITR, scale-to-zero,
  connection pooling, and a $0 dev tier. Region-pinned, SOC 2 / ISO 27001.
- **AWS RDS / Aurora**: managed but heavier operational footprint; no branching
  or scale-to-zero; higher minimum cost.
- **Supabase**: managed Postgres with additional features (Auth, Realtime) the
  project does not need; adds surface area.
- **Self-host Postgres only**: $0 infra but full ops burden; retained as the
  `compose.selfhost.yml` profile rather than the default.

## Decision

Neon is the default managed Postgres. The self-host Compose profile remains for
offline / air-gapped installs. Production sizing assumes a paid Neon Launch plan
(~$15–22/mo) or the self-host profile.

## Consequences

- **Positive**: Branch-per-PR CI parity (ephemeral Neon branches); PITR
  (RPO ≤ 1 h); scale-to-zero for non-prod; $0 dev tier for demo/eval;
  connection pooling handled by Neon.
- **Negative**: Vendor dependency; free tier limits (1 GB storage, 100 CU-hours,
  5 GB egress) are demo/eval only; cold starts on scale-to-zero (disable on
  Launch for latency-critical production).
- **Migration path**: `pg_dump` keeps data portable; the self-host profile
  mirrors schema via `init_db.py` and Alembic migrations.

## Alternatives considered

- RDS / Aurora / Supabase (rejected: heavier ops, no branching, higher cost)
- Self-host only as default (rejected: ops burden; retained as profile)
