# ADR 0004: Provider abstraction, Gemini default

## Status

Accepted

## Context

TriageDesk calls models for three capabilities: decide, embed, generate. The
default providers are Gemini (Decisions), NVIDIA NIM (Nemotron embeddings), and
Anthropic (Claude Haiku). To avoid vendor lock-in and support air-gapped /
local deployments, the core must not import provider SDKs directly in business
logic.

Options considered:

- **Hardcode Gemini / Anthropic / NVIDIA SDKs**: simplest initially, but makes
  switching providers or adding a local fallback a rewrite.
- **Provider abstraction with adapters**: define `DecisionProvider`,
  `EmbeddingProvider`, `GenerationProvider` interfaces; implement one adapter
  per provider (Gemini Decisions, Anthropic, NVIDIA NIM, OpenAI-compatible
  local, fake for tests). Provider selection is a config switch
  (`DECISION_PROVIDER`, `EMBEDDING_PROVIDER`, `GENERATION_PROVIDER`).

## Decision

Use provider abstraction with Gemini as the default for decisions, NVIDIA NIM
for embeddings, and Anthropic for generation. Exact model IDs are pinned in
`config/models.yaml`, never hardcoded in business logic.

## Consequences

- **Positive**: Adding Ollama / vLLM / local models is a new adapter, not a
  rewrite; tests run with the `fake` provider and zero API keys; pricing changes
  are config, not code.
- **Negative**: Adapter indirection adds a thin layer; each adapter must handle
  retries, timeouts, and token accounting consistently.
- **Nemotron rule**: embedding calls pass `input_type=passage` when indexing and
  `input_type=query` when searching; wrong mode silently destroys recall.

## Alternatives considered

- Hardcoded provider SDKs (rejected: lock-in, no local fallback path)
