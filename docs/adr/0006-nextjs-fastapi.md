# ADR 0006: Next.js + FastAPI

## Status

Accepted

## Context

The frontend needs a modern, type-safe UI (requester portal, agent inbox, admin).
The backend needs Python for the ML/eval ecosystem (embeddings, Decision API,
groundedness gate, cost ledger). Options considered:

- **Single full-stack framework (e.g. NestJS/Fastify or Django)**: one language
  end-to-end, but the Python ML/eval ecosystem is substantially better for
  embeddings, rerankers, and evaluation harnesses.
- **Next.js + FastAPI**: TypeScript frontend with shadcn/ui and TanStack Query;
  Python backend with FastAPI, Pydantic v2, SQLAlchemy 2.0. Typed API boundary
  via OpenAPI → generated TypeScript client.

## Decision

Use Next.js 15 (App Router) + Tailwind v4 + shadcn/ui for the frontend and
FastAPI + Python 3.12 for the backend. The API boundary is typed via OpenAPI.

## Consequences

- **Positive**: Best tool for each side (React ecosystem for UI, Python ML
  ecosystem for AI); typed API contract; frontend and backend can evolve
  independently.
- **Negative**: Two repositories/deployables (though one git repo), two
  runtimes to manage, CORS/cookie configuration between origins.

## Alternatives considered

- Single full-stack framework (rejected: Python ML ecosystem advantage)
