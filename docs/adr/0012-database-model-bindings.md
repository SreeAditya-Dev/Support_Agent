# ADR 0012: Per-org model bindings in the database, resolved DB → env → fake

## Status

Accepted (implemented in Phase 3 of `docs/plans/rbac-abac-admin-console.md`;
migrations 0010 and 0012; `app/providers/resolver.py`)

## Context

ADR 0004 put every model behind a provider interface selected by environment variables
(`DECISION_PROVIDER`, `EMBEDDING_PROVIDER`, `GENERATION_PROVIDER`), each defaulting to
`fake` so the app and tests run with zero keys. That is right for a single deployment and
wrong for a product: a tenant cannot bring their own key, their own endpoint, or pick a
cheaper model, and changing any of it means an operator editing `.env` and restarting
uvicorn (settings and provider factories are `lru_cache`d per process).

Options considered:

1. **Keep env-only**, add more variables per tenant. Does not scale past one tenant and
   needs a deploy for every change.
2. **DB config that replaces the env path.** Breaks the zero-key default that keeps the
   test suite hermetic and the first run frictionless.
3. **DB config layered over the env path**, with env as the fallback.

## Decision

Option 3. `(org_id, purpose)` resolves through `app/providers/resolver.py`:

1. **DB** — an `active` `model_bindings` row for the purpose whose `provider_credentials`
   row is not `disabled`.
2. **Env** — the existing `*_PROVIDER=live` behaviour, unchanged.
3. **Fake** — the offline provider.

- Four purposes, one binding each: **decision**, **generation**, **embedding**,
  **groundedness**.
- A binding may name **one** fallback credential + model. Fallback is resolved **one level
  and never chained**, so a misconfiguration cannot build a cycle or a long retry tail. A
  call that used the fallback records `fallback_from`.
- `OpenAICompatibleProvider` covers any OpenAI-shaped endpoint, so a custom base URL is a
  credential field rather than a new adapter. **Mistral** is a seventh kind (`mistral`, migration
  0013): its chat models use that same adapter, but its embeddings use a native adapter that
  zero-pads `mistral-embed`'s 1024 dimensions to the 1536-wide index (padding preserves cosine
  similarity exactly).
- **Cache**: a module-level dict keyed by `(org_id, purpose, model_config_version)` with a
  60 s TTL. Every credential or binding write bumps the org's
  `settings.model_config_version`, so a change is visible immediately in the writing
  process and within a minute in any other worker.
- **Pricing is per binding**: `input_price_per_mtok` / `output_price_per_mtok` override the
  code table in `app/services/pricing.py` and feed `estimate_cost` and the `model_calls`
  ledger. A binding with no price is badged `Unpriced`, because a BYO model priced at
  $0.00 would make the budget guard silently useless.
- **Guards at save time**, not at request time: an embedding model whose test call returns
  the wrong vector length is blocked against `EMBEDDING_DIMENSIONS`; a decision model that
  fails the contract test is marked `calibrated = False` and capped at the `review` band
  rather than allowed to auto-route; custom endpoints go through the existing SSRF
  validator (https-only, no redirects, rate limited).

## Exceptions and consequences

- Three config layers exist. The resolver's `source` field (`db` / `env` / `fake`) is on
  every `ResolvedModel` so a surprising answer can be traced to its layer.
- Changing the **embedding** binding changes the vector space. Dimensions can match while
  the space does not, which degrades recall and dedupe silently, so rows carry
  `embedding_model` and the admin UI shows an impact panel with a reindex action. The
  panel is informational and never blocks the save — an owner mid-incident must still be
  able to change the model.
- `model_calls` must be written by anything that calls a model, or `/analytics/costs`
  undercounts. The ledger covers routing, embedding, dedupe, generation and groundedness;
  it is not the whole bill.
- Env configuration is preserved exactly, so existing deployments and the hermetic test
  suite are unaffected: `tests/conftest.py` still pins all three switches to `fake`.
- Budget enforcement defaults to `warn`; `block` is opt-in.

## Verification

- `tests/test_resolver*.py`: db > env > fake order, disabled credential skipped, cache
  invalidation on `model_config_version` bump, nested fallback resolved one level only.
- `tests/test_provider_config*.py`: discovery parsers per kind with recorded fixtures,
  malformed payloads, timeout, catalog fallback, SSRF rejection, dimension mismatch
  blocked.
- `tests/test_phase3_integration.py` (`RUN_DB_TESTS=1`): primary → fallback call path with
  `fallback_from` recorded, price override reflected in `/analytics/costs`, budget block
  path.
- `tests/test_schema_parity.py`: migrations and `scripts/init_db.py` agree on the new
  tables and their RLS policies.
