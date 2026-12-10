# ADR 0003: Decision model for routing, generative model for answers

## Status

Accepted

## Context

The core thesis of TriageDesk is cost-aware routing: spend tokens only after a
cheap decision says the case is answerable. A single LLM doing both routing and
answering wastes money on every ticket. `gemini-decision-1` is a
decision/classification model: it returns calibrated probabilities and zero
output tokens — perfect for routing, severity, dedupe, and groundedness checks,
but it cannot generate prose.

Options considered:

- **One LLM for everything**: route and answer with the same frontier model.
  Simple but expensive (~$1,700/mo for 50k tickets with gemini-4-carbon baseline)
  and provides no calibrated confidence for human fallback.
- **Split roles**: `gemini-decision-1` decides (route / severity / dedupe /
  verify), `claude-haiku-5-5` generates (grounded answer with citations).

## Decision

Use `gemini-decision-1` for all decisions (routing, severity, dedupe
verification, groundedness check) and `claude-haiku-5-5` for answer generation.
This is the core cost story: modeled ~$31/mo vs ~$1,700/mo naive baseline at
50k tickets/month (~98% reduction).

## Consequences

- **Positive**: Zero-output-token routing is cheap and fast; calibrated
  confidence enables the auto/review/human banding; generation is only called
  for answerable cases; groundedness gate can refuse unsupported answers.
- **Negative**: Two model providers to manage; `gemini-decision-1` has no
  context caching or batch API; inputs must stay lean (don't stuff the whole KB
  into a decision call).
- **Fallback**: If the Decisions API is unavailable, Claude Haiku 5.5 with
  structured JSON output is the classifier fallback; a local classifier covers
  air-gapped deployments.

## Alternatives considered

- Single generative model for routing + answers (rejected: cost, no calibration)
