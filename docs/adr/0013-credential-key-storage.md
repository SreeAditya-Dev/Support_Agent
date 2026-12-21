# ADR 0013: Provider API keys encrypted with a dedicated Fernet key list

## Status

Accepted (implemented in Phase 3 of `docs/plans/rbac-abac-admin-console.md`;
`app/core/crypto.py`, migration 0010)

## Context

ADR 0012 lets a tenant store their own provider API key. A stored key is a credential
that can be spent, so it cannot sit in a column in plaintext, and it cannot be readable
from an API response, a log line, or an audit diff.

Options considered:

1. **Plaintext column**, protected by RLS alone. One `SELECT` by anyone with database
   access — including a backup, a snapshot, or a support query — exposes every tenant's
   keys.
2. **Encrypt with a key derived from `SECRET_KEY`.** No new secret to manage, but
   rotating the JWT signing secret would brick every stored provider key, and the
   development default (`dev-only-change-me`) is not a secret at all.
3. **A dedicated encryption key**, separate from `SECRET_KEY`.
4. **KMS/HSM.** Correct long-term, but a deployment dependency the project does not have.

## Decision

Option 3 now, option 4 as a follow-up.

- `app/core/crypto.py` wraps `cryptography`'s `MultiFernet` over
  **`CREDENTIALS_ENCRYPTION_KEY`**, a comma-separated list of urlsafe-base64 32-byte keys.
  The **first entry encrypts; every entry decrypts**, which is what makes rotation a
  two-deploy, zero-downtime operation (`docs/runbooks/key-rotation.md`).
- The key is **never derived from `secret_key`**: the two secrets rotate on different
  schedules for different reasons.
- `key_version` on a row is the number of keys configured when it was written
  (`[A]` → 1, `[B,A]` → 2), so rotation can tell which rows are still on the old
  generation. `POST /admin/providers/rotate-keys` re-encrypts an org's rows in one
  transaction and writes one audit row.
- **Startup**: outside development a missing or malformed key raises `CryptoConfigError`
  and the app refuses to start. In development it generates an ephemeral in-memory key,
  logs a loud warning, and tags rows `key_version = 0` so the UI can say they will not
  survive a restart.
- **Writes fail closed.** With no usable key a credential write raises
  `KeyUnavailableError` (503); plaintext is never stored as a fallback.
- **Stored**: ciphertext, `last4`, a SHA-256 `fingerprint` (cache keys and "did the key
  change" detection), `key_version`. The key itself is **never returned** — reads expose
  `has_key`, `last4`, `status`, `last_checked_at`.
- `PATCH` semantics are explicit because omission and clearing must differ: field omitted
  → unchanged, `null` → unchanged, `""` → clear the key.
- `redact_key_fields` replaces key material with `***` in audit diffs and log extras. Its
  match list is deliberately broad and case-insensitive: a false positive redacts a
  harmless field, a false negative leaks a credential.

## Exceptions and consequences

- The key is in the environment, so anyone who can read the environment of a running
  process can decrypt the column. This raises the bar against database and backup
  exposure, not against host compromise — KMS is the fix and is a follow-up.
- Losing `CREDENTIALS_ENCRYPTION_KEY` with no copy makes every stored provider key
  unrecoverable. They must be re-entered; nothing else is lost, since the ciphertext is
  the only thing encrypted.
- Development rows written under an ephemeral key (`key_version = 0`) cannot be decrypted
  after a restart and are rejected with a message that says to re-enter the credential.
- Rotating `CREDENTIALS_ENCRYPTION_KEY` re-encrypts at rest; it does **not** change the
  provider keys themselves. A suspected compromise means rotating the keys at the
  provider too.

## Verification

- `tests/test_crypto.py`: encrypt/decrypt round-trip, wrong key fails closed, fingerprint
  stable, masked repr, `key_version` rotation, decrypt fails when the key is absent,
  redaction of nested mappings.
- Leak tests: the plaintext key never appears in a response body or a captured log line,
  and the audit diff stores `***`.
- `docs/runbooks/key-rotation.md`: the operational procedure and its failure modes.
