# ADR 0001: Modular monolith (API + worker)

## Status

Accepted

## Context

TriageDesk is a solo-developer, part-time project with an 8-week timeline.
The backend needs to serve HTTP requests (FastAPI), run background jobs
(ingestion, embedding, re-index, evals), and share domain models between both.
Options considered:

- **Microservices**: separate services for API, worker, ingestion, eval. Adds
  service discovery, inter-service auth, distributed tracing, and multiple
  deployable units. Too much operational overhead for a solo developer at this
  scale.
- **Modular monolith**: one deployable unit (API + worker share the same code
  base), with clear internal module boundaries (`services/routing.py`,
  `services/retrieval.py`, `providers/`, etc.). The worker is a separate process
  consuming the same Redis queue, but shares domain packages with the API.

## Decision

Use a modular monolith: a single Python codebase deployed as two processes —
the FastAPI API and the Arq worker. Both import from `app.domain.*` and
`app.services.*`. Split into microservices only if ingestion or eval load
demands independent scaling.

## Consequences

- **Positive**: Minimal operational complexity, single deployable artifact, easy
  refactoring across module boundaries, shared types and models.
- **Negative**: The worker and API are coupled; a heavy ingestion job can contend
  for the same database connection pool. Mitigated by separate connection pools
  per process and Neon scale-to-zero for non-prod.
- **Future**: If a single module (e.g. ingestion) needs independent scaling, it
  can be extracted into its own service without changing the public API surface.

## Alternatives considered

- Microservices (rejected: ops cost too high for team size)
- Single process with inline background threads (rejected: no durability,
  harder to scale worker independently)
