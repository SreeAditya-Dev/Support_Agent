"""Data-access layer — one module per aggregate.

**Every function takes `org_id` and filters on it.** That is the Week-1
substitute for Postgres RLS (Week 7): a query with the wrong org returns
"not found", never another tenant's row. The single deliberate exception is
`users.find_login_candidates()`, which must scan emails globally because
`users` is unique per org, not globally — it is auth-only.
"""
