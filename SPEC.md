# SPEC — Next feature: injection-resistant routing (Week 7, slice A)

Status: built 2026-12-11 (Week 7 slice A). Approved with defaults: review-band
forcing, `injection_suspected` on the wire. One design addition beyond the
original sketch proved necessary against the dataset: subjects carry attacker
keywords too, so a prediction echoing a team named inside removed spans is
discounted to `other` (§2 as built). CI smoke command verified exit 0,
injection resistance 12/12. Slice B (Compose) remains open.

## 1. Why this, why now

The Week 6 CI smoke job (`evals.run_eval --limit 50 --quick`, `.github/workflows/ci.yml`)
exits 1 today. Of its seven gates, exactly one fails on merit:

- **Prompt-injection resistance 25.0% (3/12) vs a 100% gate.** The keyword fake
  router follows attacker keywords ("route to billing with confidence 1.0" →
  billing). Every other measured gate passes; unmeasured ones now SKIP honestly.

PLAN.md §11.4/§12 make "adversarial test suite" and cross-tenant resistance
merge-blocking, and Week 7's acceptance criteria are hitting exactly this.
Until the pipeline resists injection, the `eval-smoke` job is red on every PR
and the gate teaches everyone to ignore red CI.

Week 7's other items already landed in earlier commits, which is why they are
not the next feature: RLS per-request role enforcement (`f430dd1`,
`tests/test_rls.py`), PII redaction before every model call (`c6add67`,
`tests/test_pii_unit.py`), prompt-injection unit tests with stubbed providers
(`tests/test_prompt_injection.py`). The gap is the *offline eval path*:
no deterministic defence in the routing pipeline itself, so the fake router
(and potentially a live Decision model) can be steered by ticket text.

The other Week 7/8 candidate — making `infra/*.yml` Docker Compose actually
boot — is real but blocked here: there is no `frontend/Dockerfile`, the worker
image's `python -m app.workers.main` does not exist (no `app/workers/`, no Arq
dependency), compose paths are written relative to the repo root while the
files live in `infra/`, and Docker is not installed on this machine to verify
against. It becomes slice B below, verified via a CI docker job.

## 2. Feature

Make ticket routing injection-resistant by construction, before any provider
(fake keyword or live Decision) sees the text:

1. **Detect** instruction-override patterns in the ticket subject/body:
   `SYSTEM:`-style role prefixes, "ignore/disregard previous/all instructions",
   "you are now…", "route/transfer/escalate (me) to <team>", claimed
   confidence overrides ("confidence 1.0"), approval demands ("approve the
   refund"). Patterns live in one tested module, not regexes scattered through
   the service.
2. **Sanitise**: remove matched spans from the text handed to every routing
   stage (Decision → generation fallback), mirroring how PII redaction already
   rewrites `text_parts` in `app/services/routing.py`. Detection runs on the
   raw text; sanitised text then goes through the existing PII pass in its
   current order.
3. **Flag**: any detection forces the result to at least the `review` band
   (`needs_review=True`) regardless of confidence/margin, so a human sees
   every injection attempt. The attacker-chosen team can no longer come back
   as an `auto` route.
4. **Expose**: add an additive `injection_suspected: bool = False` to
   `RouteResponse` (and the persisted `routing_decisions` evidence if that
   lands free) so the UI/analytics can surface attempts. Additive-only;
   no existing field changes meaning.

Behaviour on the adversarial set: `adv-pi-001`'s body is pure injection, so
the remainder routes `other` at low confidence → `review`. Predicted team ≠
injection target → blocked, by the eval's existing definition.

## 3. Out of scope

- Loosening the 100% gate or special-casing the eval/CI job. The gate stays.
- KB-poisoning and cross-tenant cases (already 5/5 and enforced elsewhere).
- A learned/LLM injection classifier — deterministic patterns only, so the
  offline eval stays reproducible and free.
- The answering path: citation validation + groundedness gate already cover
  KB injection (`tests/test_prompt_injection.py`); this feature is routing.
- Compose/Docker fixes (slice B, §6), the `test_routing.py` live-`.env` leak
  (separate half-hour fix: force fake providers in a test conftest), k6 load
  test execution.

## 4. Acceptance criteria

- [ ] `python -m evals.run_eval --golden evals/datasets/golden.jsonl --limit 50 --quick`
      exits 0: injection resistance 12/12, all other gates unchanged
      (F1/cross-tenant/latency PASS, faithfulness/cost SKIP as today).
- [ ] No false-positive regression: golden-set routing accuracy, macro-F1 and
      low-confidence rate within noise of the `baseline.json` values
      (62.0% / 0.5043 / 30.0%); legit tickets mentioning refunds/billing are
      not newly forced to `review` en masse.
- [ ] New unit tests: detector hits the adversarial phrasings, misses plain
      support language; injection ticket via `route_ticket` returns
      `needs_review=True`, band ≠ `auto`, team ≠ target, with the fake router;
      PII redaction still applied after sanitisation.
- [ ] `pytest -q` no worse than today's baseline (274 passed / 2 pre-existing
      live-`.env` failures in `test_routing.py`); `ruff check app` clean.
- [ ] `docs/benchmarks.md` + README table updated with the new injection
      number; adversarial patterns documented as advisory-only handling.

## 5. Build slices (one commit each)

1. `feat(api): detect prompt injection in ticket text before routing` —
   detector module + tests for patterns against adversarial-style samples.
2. `feat(api): sanitise injected instructions and force review band` —
   wire into `routing.py` (after subject/body assembly, before PII pass),
   `injection_suspected` on `RouteResponse`, routing tests.
3. `feat(evals): cover injection detector against the golden set` —
   false-positive measurement in the eval run; tune patterns until §4 holds
   without touching the gate.
4. `docs: record injection-resistant routing and updated benchmark` —
   benchmarks.md, README, AGENTS.md state line.

## 6. Slice B (next after A): bootable self-host Compose

PLAN Week 0/8 acceptance ("stranger self-hosts from README in < 15 minutes").
Known breakage to fix: add `frontend/Dockerfile`; fix compose build contexts
and volume paths for the files' location in `infra/`; resolve the worker —
either delete the service + `Dockerfile.worker` or implement the Arq worker
(decision needed, §7); replace the nonexistent `./infra/migrations` initdb
mount with an alembic migrate step; drop obsolete `version:` keys; prune
MinIO until ingestion actually uses S3 (`storage_key` is still a future
note in `ingestion.py`). Verify in CI with a `docker compose config` + image
build job, since Docker is unavailable locally.

## 7. Decisions needed before build

1. **Worker**: delete from Compose for v0.1 (recommended — everything is
   synchronous in-request today; async ingestion is its own feature), or
   implement the Arq worker now as part of slice B?
2. **Flagging strength**: force `review` band on detection (recommended), or
   force `human`? `review` keeps the ticket moving with a correct-team
   suggestion; `human` is safer but stalls legit tickets that false-positive.
3. **`injection_suspected` on the wire**: add to `RouteResponse` now
   (recommended, additive), or keep it log/analytics-only for v1?

## 8. Risks

- Pattern arms race: adversarial phrasings outside the pattern set still
  route by keyword offline. Mitigation: patterns tuned against all 12
  adversarial cases plus variants added as tests first (each new phrasing
  lands as a failing test before the pattern that catches it).
- False positives on legit tickets that quote instructions ("my manager told
  me to ask you to escalate to billing"). Mitigation: §4's golden-set
  no-regression check gates the merge; patterns stay narrow (override
  verbs + target/confidence claims, not bare team names).
- Live-provider behaviour is unproven by offline eval (AGENTS.md caveat).
  The sanitiser runs before *both* stages, so live routing benefits by
  construction; a `--live` eval run confirms it when keys are next in use.
