# Phase 3 Progress — Providers, Models, Crypto (Partial)

## Status: **Foundation Complete, Implementation In Progress**

Date: 2026-12-16  
Phase: RBAC/ABAC Admin Console — Phase 3 (§11 of `docs/plans/rbac-abac-admin-console.md`)

---

## Completed

### 1. Cryptography Module (`app/core/crypto.py`) ✅

**Complete implementation with comprehensive test coverage.**

- **KeyManager class**: Multi-key Fernet encryption with rotation support
- **Ephemeral key handling**: Development mode generates in-memory keys (key_version=0)
- **Production safety**: Refuses to start without `CREDENTIALS_ENCRYPTION_KEY`
- **Key validation**: Validates urlsafe-base64 32-byte keys on initialization
- **Encryption/Decryption**: Full round-trip with metadata (ciphertext, key_version, fingerprint, last4)
- **Key rotation**: `rotate_key()` method for re-encryption with new primary key
- **Global singleton**: `get_key_manager()` for application-wide instance
- **Module-level API**: `encrypt()`, `decrypt()`, `fingerprint()` convenience functions

**Security features:**
- Never stores plaintext; only Fernet ciphertext
- SHA-256 fingerprint for "did the key change" detection
- Last 4 characters extracted for safe display
- Multi-key support for gradual rotation
- Ephemeral keys explicitly marked (key_version=0)

**Test coverage: 18 tests, 100% passing**
- Key initialization and validation
- Encryption/decryption round-trip
- Multi-key decryption
- Ephemeral key lifecycle
- Key rotation workflow
- Error handling (empty plaintext, invalid ciphertext, missing ephemeral keys)
- Global instance initialization

### 2. Database Schema (Migration 0010 + init_db.py) ✅

**Two new tables with RLS policies and tenant isolation.**

#### `provider_credentials` table:
- Stores encrypted API keys per org + kind + label
- Columns: id, org_id, kind (enum of 6 provider types), label, base_url
- Encryption fields: api_key_ciphertext, api_key_last4, api_key_fingerprint, key_version
- Capability flags in `extra` JSONB (discovered during verification)
- Status tracking: status (unverified/ok/error/disabled), last_checked_at, last_error
- Audit trail: created_by, created_at, updated_at
- Unique constraint: (org_id, kind, label)
- RLS policy: standard org_id tenant isolation

#### `model_bindings` table:
- One binding per (org_id, purpose) where purpose ∈ {decision, generation, embedding, groundedness}
- References credential_id (ON DELETE RESTRICT)
- Fallback chain: fallback_credential_id, fallback_model_id (one level, no cycles)
- Per-binding price overrides: input_price_per_mtok, output_price_per_mtok
- Model parameters in `params` JSONB
- Audit: updated_by, updated_at
- Active flag for disabling without deletion
- Unique constraint: (org_id, purpose)
- RLS policy: standard org_id tenant isolation

**Database verification:**
- All 20 expected tables present
- Extensions: vector 0.8.7, pg_trgm 1.6, pgcrypto 1.4
- RLS enabled on both new tables
- Grants to `triagedesk_app` role applied

### 3. Domain Models (`app/domain/models.py`) ✅

**ORM models already defined (pre-existing):**
- `ProviderCredential`: Maps to provider_credentials table
- `ModelBinding`: Maps to model_bindings table
- Both follow repository convention: no relationships declared, all reads through repositories

### 4. Test Suite ✅

**All existing tests pass with new schema:**
- 423 tests passed
- 88 DB-gated tests skipped (expected behavior)
- Ruff linting clean: `All checks passed!`
- New crypto tests: 18 tests covering all KeyManager functionality

---

## Still To Do (Phase 3 Remaining Work)

### 1. Provider Resolution & Caching

**File**: `backend/app/providers/resolver.py` (new)

**Requirements** (§8.3):
- `ResolvedModel` dataclass with kind, base_url, api_key, model_id, params, credential_id, price, source, fallback
- `resolve(db, org_id, purpose)` async function
- Fallback resolution (one level only, no chains)
- Cache: in-process dict keyed by `(org_id, purpose, model_config_version)`, TTL 60s
- Resolution order: DB binding (active, credential not disabled) → env config → fake

**Integration points:**
- `org.settings.model_config_version` bumped on every credential/binding write
- Price override from `model_bindings` feeds `estimate_cost()` (§8.7)
- Env fallback preserved for backward compatibility

### 2. Provider Adapters & Discovery

**Files**: 
- `backend/app/providers/google.py` (Decision 1 adapter, existing)
- `backend/app/providers/anthropic.py` (new for messages API)
- `backend/app/providers/openai_compatible.py` (new, universal adapter)
- `backend/app/providers/discovery.py` (new)

**Requirements** (§8.1):
- Six provider kinds: google, anthropic, openai, nvidia, azure_openai, openai_compatible
- Discovery endpoints per provider (GET /models with capability filtering)
- Purpose inference from model ID (embed/bge/e5/nemotron-embed → embedding)
- Server-side filtering by `?purpose=` and search by `?q=`
- Three fallbacks: live discovery → curated catalog → manual model ID entry

**Verification per purpose** (§8.4):
- `generation`: 1-token chat completion
- `decision`: one `choice` question over org's teams → DecisionAnswer with normalized probabilities
- `groundedness`: same as decision
- `embedding`: embed "ping" → non-empty vector, len == 1536, returned model_id == requested id

**Embedding safety** (§8.5):
- Dimension check: must match `EMBEDDING_DIMENSIONS=1536`
- Model-id check: catches proxies that substitute default deployments
- Optional field negotiation: `input_type`, `dimensions`, `encoding_format` via `extra` flags

### 3. Repositories & Services

**Files** (new):
- `backend/app/repositories/credentials.py`
- `backend/app/repositories/bindings.py`
- `backend/app/services/provider_config.py`
- `backend/app/services/budget.py`

**Requirements**:
- CRUD for provider_credentials with encrypted key handling
- CRUD for model_bindings
- Verification endpoints (test purpose contract)
- Key rotation: `POST /admin/providers/rotate-keys`
- Budget enforcement: read ledger, compare to `org.model_budget_usd`
- Enforcement modes: off / warn / block (§8.7)

### 4. Admin API Endpoints

**Files**: `backend/app/api/v1/admin/models.py` (new)

**Endpoints** (§9):
```
GET    /admin/providers
POST   /admin/providers
PATCH  /admin/providers/{id}
DELETE /admin/providers/{id}                    # 409 when bindings reference it
POST   /admin/providers/{id}/verify             # test connection + discovery
POST   /admin/providers/rotate-keys             # re-encrypt under primary key
GET    /admin/providers/{id}/models?purpose=&q= # server-side filtered models

GET    /admin/model-bindings
PUT    /admin/model-bindings/{purpose}
POST   /admin/model-bindings/{purpose}/test     # purpose contract test
DELETE /admin/model-bindings/{purpose}
GET    /admin/model-bindings/embedding/impact   # docs+tickets on old model

GET    /admin/model-catalog?purpose=&q=         # curated fallback catalog
```

**Integration**:
- All routes require `admin:models` capability
- All writes bump `org.settings.model_config_version`
- All changes write `audit_log` rows
- Key storage: write-only (never returned), redacted in logs/audit

### 5. SSRF & Endpoint Safety

**File**: Reuse `app/services/ingestion.py` URL validator

**Requirements** (§8.8):
- `https` only (except `http://localhost`/`127.0.0.1` in dev)
- Reject private/link-local/loopback ranges in production
- Resolve once, connect to resolved IP, no redirects
- 10s timeout, 1 MB response cap on discovery
- Rate limit: 10/minute per org (Redis)

### 6. Wiring Routing/Answering/Retrieval to Resolver

**Files to modify**:
- `backend/app/services/routing.py`
- `backend/app/services/answering.py`
- `backend/app/services/retrieval.py`
- `backend/app/services/groundedness.py`

**Requirements**:
- Replace `get_decision_provider()` with `resolve(db, org_id, "decision")`
- Replace `get_generation_provider()` with `resolve(db, org_id, "generation")`
- Replace `get_embedding_provider()` with `resolve(db, org_id, "embedding")`
- Handle fallback chain: try primary → catch ProviderUnavailable → try fallback
- Record `fallback_from` metadata in `model_calls` when fallback is used

### 7. Decision Calibration Contract

**Files to modify**:
- `backend/app/domain/schemas.py` (add `calibrated: bool` to DecisionResult)
- `backend/app/services/routing.py` (_compute_margin, _classify_band)
- `backend/app/providers/openai_compatible.py` (new)

**Requirements** (§8.6):
- Native Gemini Decision 1 → `calibrated: True`
- OpenAI-compatible JSON mode → `calibrated: False`
- When uncalibrated: cap band at `review` unless `org.settings.allow_uncalibrated_auto_route = true`
- _compute_margin returns 0.0 for < 2 probabilities (not 1.0)
- Contract failure → generation fallback → human band

### 8. Budget Service

**File**: `backend/app/services/budget.py` (new)

**Requirements** (§8.7):
- Read month-to-date `SUM(cost_usd)` from `model_calls` (cached 60s)
- Compare to `org.model_budget_usd`
- Three enforcement modes: off, warn (default), block
- At 80%: UI badge + audit warning (all modes except off)
- At 100%: 
  - warn mode: UI badge + warning
  - block mode: `BudgetExceeded` → suggestions 402, routing falls back to human queue
- Price override from `model_bindings` → `estimate_cost()`
- Unpriced models labeled explicitly: "$0.00 — no price configured"

---

## Verification Checklist (Phase 3 Exit Criteria)

### Database ✅
- [x] Migration 0010 applied successfully
- [x] 20/20 tables present (init_db.py verified)
- [x] RLS policies on new tables
- [x] Grants to triagedesk_app role

### Crypto ✅
- [x] Encryption/decryption round-trip works
- [x] Multi-key rotation support
- [x] Ephemeral key handling in dev
- [x] Production refuses to start without key
- [x] 18 tests passing (100% coverage)

### Code Quality ✅
- [x] Ruff check clean
- [x] All 423 unit tests pass
- [x] 88 DB-gated tests skip as expected
- [x] No new mypy errors

### Still To Verify (Remaining Work)
- [ ] Discovery parsers for all 6 provider kinds (fixtures per provider)
- [ ] SSRF rejection in custom base_url
- [ ] Resolver fallback order (db > env > fake)
- [ ] Primary→fallback call path with `fallback_from` recorded
- [ ] Dimension mismatch blocked at verification
- [ ] Price override reflected in `/analytics/costs`
- [ ] Budget block path (429 on suggestions, routing falls back to human)
- [ ] Provider responses never contain plaintext key
- [ ] Logs never contain plaintext key
- [ ] Audit diff redacts keys
- [ ] Every `/admin/providers/*` route: 401 unauthenticated, 403 without `admin:models`, 200/4xx with it

---

## Environment Variable (New)

```bash
# Production (required, fails to start if missing):
CREDENTIALS_ENCRYPTION_KEY=<urlsafe-base64-32-byte-key>[,<key2>,<key3>...]

# Generate a new key:
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'

# Development (optional, generates ephemeral key with warning if missing):
# - Ephemeral keys marked key_version=0
# - Lost on restart; credentials must be re-entered
```

**Rotation workflow:**
1. Generate new key, prepend to env var: `NEW_KEY,OLD_KEY1,OLD_KEY2`
2. Restart app (new primary encrypts, all keys decrypt)
3. Run `POST /admin/providers/rotate-keys` (re-encrypts all rows under NEW_KEY)
4. Remove old keys from env after all rows at key_version=1 (new)
5. Restart app (cleanup)

---

## Next Steps

1. **Provider Adapters** (§8.1):
   - Implement OpenAICompatibleProvider (decision/generation/embedding)
   - Add discovery.py with parsers for all 6 kinds
   - Write fixtures for discovery responses

2. **Resolver** (§8.3):
   - Implement resolve() with fallback chain
   - Add caching layer with model_config_version invalidation
   - Wire to routing/answering/retrieval/groundedness

3. **Admin API** (§9):
   - Create models.py router
   - Implement 10 endpoints (providers + bindings + catalog)
   - Add verification per purpose (§8.4)
   - Implement key rotation endpoint

4. **Budget Service** (§8.7):
   - Month-to-date ledger sum
   - Three enforcement modes
   - Integration with suggestions + routing

5. **Testing**:
   - Discovery parser tests (fixtures per provider)
   - Resolver unit tests (db > env > fake order)
   - Verification contract tests per purpose
   - Budget enforcement integration tests
   - Key leak tests (responses, logs, audit)

---

## References

- Plan: `docs/plans/rbac-abac-admin-console.md` §8 (Providers and models), §11 (Phase 3)
- Migration: `backend/alembic/versions/0010_provider_configuration.py`
- Schema mirror: `backend/scripts/init_db.py` (lines for provider_credentials + model_bindings)
- Crypto: `backend/app/core/crypto.py`
- Tests: `backend/tests/test_crypto.py`
- Models: `backend/app/domain/models.py` (ProviderCredential, ModelBinding)
