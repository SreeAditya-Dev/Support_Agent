# Runbook — rotating `CREDENTIALS_ENCRYPTION_KEY`

Covers the key that encrypts stored provider API keys (`provider_credentials.api_key_ciphertext`).
It is **not** `SECRET_KEY` (JWT signing) and the two are never derived from each other: rotating
one must not touch the other. See ADR 0013 and plan §8.2.

## What the key is

- A urlsafe-base64 32-byte Fernet key, generated with:

  ```powershell
  backend\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
  ```

- `CREDENTIALS_ENCRYPTION_KEY` is a **comma-separated list**. The first entry encrypts; every
  entry decrypts. That is what makes rotation a two-deploy operation with no downtime.
- `key_version` on each row is the number of keys configured when the row was written
  (`[A]` → 1, `[B,A]` → 2), so a row's version says which generation encrypted it.
  `key_version = 0` marks a row written under a development ephemeral key — it cannot be
  decrypted after a restart and must be re-entered by hand.

Outside development, the app **refuses to start** without the key (`CryptoConfigError`). In
development with no key it generates an ephemeral one, logs a loud warning, and writes
`key_version = 0`.

## Rotate

1. **Generate** the new key `B`. Keep the current key `A`.

2. **Deploy with both, new one first:**

   ```
   CREDENTIALS_ENCRYPTION_KEY=<B>,<A>
   ```

   Restart every API process. Nothing is re-encrypted yet: existing rows still decrypt under `A`,
   new writes go out under `B`. The app is fully functional in this state — it is safe to sit here.

3. **Re-encrypt** every row, as an owner of each org:

   ```
   POST /api/v1/admin/providers/rotate-keys
   → {"rotated": <n>}
   ```

   The endpoint decrypts with any configured key and re-encrypts under the primary, rewriting
   `key_version`. It runs in one transaction: if any row fails to decrypt the whole call rolls
   back and nothing is lost. It writes one `audit_log` row (`provider.rotate_keys`).

   Rotation is **per org** (RLS scopes the query). Run it once for every org that has credentials.

4. **Confirm** no row is left on the old generation:

   ```sql
   SELECT org_id, count(*) FROM provider_credentials
   WHERE api_key_ciphertext IS NOT NULL AND key_version < (SELECT max(key_version) FROM provider_credentials)
   GROUP BY org_id;
   ```

   Expect zero rows. Rows with `key_version = 0` are development leftovers: delete them and
   re-enter the credential.

5. **Deploy with the new key only:**

   ```
   CREDENTIALS_ENCRYPTION_KEY=<B>
   ```

   Restart. Note this resets the primary version to 1, which is expected — version is a position
   in the list, not a global counter.

6. **Destroy** `A` in the secret store.

## If a credential cannot be decrypted

`rotate-keys` returns 500 and names the credential id. Causes, in order of likelihood:

- The old key was removed from the list too early (step 5 before step 4). Put it back and re-run.
- The row was written under a development ephemeral key (`key_version = 0`). It is unrecoverable:
  delete the credential and re-enter the API key through *Admin → AI models → Providers*.

There is no partial state to clean up — the transaction rolls back.

## Emergency: suspected key compromise

1. Rotate `CREDENTIALS_ENCRYPTION_KEY` as above. This re-encrypts at rest but **does not change
   the provider keys themselves**.
2. Rotate the provider API keys at each provider (OpenAI, Anthropic, Google, NVIDIA, Azure), then
   *Rotate key* on each provider row in the admin console. The old provider key is what an
   attacker would spend, not the Fernet key.
3. Check `audit_log` for `provider.*` actions by unexpected actors.

## Audit log retention

`audit_log` grows one row per admin mutation and is never trimmed by the app. It holds actor,
action, entity, and a before/after JSON diff with key material already replaced by `***`
(`app/core/crypto.py:redact_key_fields`), so it is safe to retain, export, and read.

There is no retention job. Until one exists, the operational position is:

- Keep rows indefinitely; the table is small (admin mutations, not traffic).
- If a tenant requires deletion, delete by `org_id` and `created_at` range. Nothing in the app
  reads old audit rows except the admin audit screen and the Overview's "last five events", so
  deletion is safe.
- Audit export and a retention policy are explicit follow-ups (plan §15), not shipped.
