# TriageDesk — Web (frontend)

Next.js 15 (App Router) · React 19 · TypeScript · Tailwind CSS v4.

## Run

```powershell
cd frontend
npm install
copy .env.local.example .env.local
npm run dev
```

<http://localhost:3000>

The backend must be running on <http://localhost:8000> (`uvicorn app.main:app --reload --port 8000`).
Provider switches default to `fake`, so no external API keys are needed for the Week 2 slice.

## Auth flow

The API owns the session. `POST /api/v1/auth/register` and `/auth/login` set an
httpOnly `td_session` cookie (SameSite=Lax) that the browser sends on every
request; the client never reads or stores a token — there is **nothing in
localStorage or sessionStorage**.

1. `AuthProvider` (`lib/auth-context.tsx`) calls `GET /me` once on load.
2. `200` → `authenticated`; the shell renders the inbox.
3. `401` → `unauthenticated`; `/` redirects to `/login`.
4. Anything else → `error` with a retry action (API down, wrong origin, …).

Every fetch goes through `lib/api.ts` with `credentials: "include"`. Logout calls
`POST /auth/logout` (the API deletes the cookie) and clears local state.

Cross-origin in dev: the API allows exactly `WEB_ORIGIN`
(`http://localhost:3000`) with credentials. Open the UI at `localhost:3000`, not
`127.0.0.1:3000`.

## Routes

| Route | Access | Purpose |
|---|---|---|
| `/login` | public | Sign in, or register a new organization (first user = owner) |
| `/` | session | Inbox: create ticket, filter list, read conversation, reply, close |
| `/kb` | owner / agent | Knowledge base: ingest (paste, upload, URL), document status, reindex, hybrid search |
| `/analytics` | owner / agent | Routing health: threshold-band mix, cost per 1k, p95 latency, per-team spread |

Both internal routes mirror the API's RBAC: a requester sees an explanatory
state with a link back to the inbox, and the **Knowledge base** / **Analytics**
links in the inbox header are only rendered for owners and agents. The guard and
the shared chrome are `components/internal-guard.tsx` and
`components/internal-shell.tsx`, so a new internal screen is two small files.

## Knowledge base UI (Week 2)

One admin screen, three sections:

1. **Ingest** — segmented Paste / Upload / URL forms sharing product, version
   and locale metadata.
   * Paste → `POST /api/v1/kb/documents` (JSON).
   * Upload → `POST /api/v1/kb/documents/upload` (multipart; the browser sets
     the boundary, so `lib/api.ts` skips `Content-Type` for `FormData`).
   * URL → `POST /api/v1/kb/sources` (one public `http(s)` page).
   Success shows the document id, chunk count, reused flag, source type and
   embedding model; failures map 413 → too large, 415 → unsupported type,
   400 → unsafe URL, 502 → fetch failed, 403 → role.
2. **Documents** — `GET /api/v1/kb/documents?status=&limit=` with status filter,
   chunk count, source URL and a per-row `POST /kb/documents/{id}/reindex`.
3. **Search** — `POST /api/v1/kb/search` with product/version/locale filters,
   `top_k` (1–50) and `max_per_document` (1–20); renders the RRF score plus the
   per-retriever vector/full-text scores for each chunk.

## AI drafts (Week 4)

The ticket detail panel carries a **Draft a reply** section for owners and agents.

- `POST /tickets/{id}/suggestions?stream=true` is read with `streamSuggestion()`
  in `lib/api.ts` — a hand-rolled SSE reader, because the shared `request()`
  helper JSON-parses the body and this endpoint sends `text/event-stream`.
- The stages (`retrieving` → `generating` → `validating`) arrive from the API as
  they actually happen, so the copy in `STAGE_COPY` reflects real progress. The
  API emits them from inside the pipeline; it does not run them on a timer.
- A draft shows its status pill, confidence, groundedness and citation count.
  `pending` can be accepted, edited first, or rejected with a reason code.
  `escalated` means the pipeline refused — either the knowledge base had nothing
  (no answer, no groundedness) or the draft failed the groundedness gate.
- Accepting posts the final text as a public message from the accepting agent;
  the requester never sees an unreviewed draft.
- The Accept button stays disabled while the draft is empty, and the API returns
  400 in the same case, so an empty draft can never be "sent" silently.

## Routing analytics (Week 3)

`/analytics` reads `GET /api/v1/analytics/routing` with an optional `from`
(ISO timestamp) selected by a window preset — 24h / 7d / 30d / all time.

- Four stat cards: decision count, share **not** auto-routed, p95 latency (with
  average confidence), and cost per 1,000 tickets.
- **Threshold bands** — `auto` / `review` / `human`, rendered as proportional
  bars. The bands come from the API, computed from confidence, the top-2 margin
  and `in_scope` per PLAN §5.3; the UI never recomputes them.
- **By predicted team** — count, average confidence and share per team.
- An empty window renders an explanatory state rather than zeroed charts.
- `avg_confidence` is nullable in the API; the table shows `—`, not `0.00`.

## Demo steps

1. Start Postgres/Redis as configured in the root `.env`, then the API and `npm run dev`.
2. Open <http://localhost:3000> → redirected to `/login`.
3. Choose **Create organization**, enter an org name, your name, email, and a
   password of 8+ characters → you land in the inbox as `owner`.
4. Create a ticket (subject, message, channel `web`) — it appears in the list and
   opens in the detail panel.
5. Reply; for owner/agent accounts the **Internal note** checkbox is available
   (requesters never receive internal messages from the API).
6. **Close ticket** sets status to `closed` (the only transition requesters may make).
7. Sign out returns to `/login`; reloading `/` now redirects again.

Agents/owners also get status, priority, and team selects in the detail panel.
Open a ticket as an owner/agent and press **Draft a reply** to run the RAG
pipeline: the panel shows the retrieval/generation/validation stages as they
happen, then the draft with its citation count and groundedness. Accept it as-is,
edit it first, or reject it with a reason. Nothing reaches the requester until an
agent accepts, and an empty knowledge base produces a refusal rather than an
invented answer.

Open **Knowledge base** from the inbox header (owners/agents only) to ingest a
document, watch its chunk count, and run a hybrid search. Open **Analytics** to
see how routing is performing for the org. User/team admin is a later week.

## Layout

```
app/
  layout.tsx          root shell + AuthProvider
  page.tsx            protected inbox (401 -> /login)
  kb/page.tsx         owner/agent KB screen (InternalGuard + InternalShell)
  analytics/page.tsx  owner/agent routing analytics (same guard + shell)
  login/page.tsx      auth screen
  globals.css         Tailwind v4 import + design tokens via @theme
components/
  login-form.tsx      sign in / register (client)
  inbox.tsx           list + detail layout, team fetch, sign out, internal links
  ticket-composer.tsx create-ticket form
  ticket-list.tsx     status/limit filters + selectable rows
  ticket-detail-panel.tsx  body, messages, reply, close, agent controls, AI draft panel
  ticket-status-badge.tsx  status pill
  suggestion-panel.tsx  AI draft: streaming stages, citations, edit-before-send, reject
  internal-guard.tsx  session + role gate for owner/agent routes
  internal-shell.tsx  shared chrome: identity, internal nav, sign out
  kb-admin.tsx        ingest/documents/search layout (no chrome of its own)
  kb-ingest.tsx       paste / upload / URL forms + success and error mapping
  kb-documents.tsx    status filter, chunk counts, reindex, source links
  kb-search.tsx       hybrid search form + RRF/vector/text score rendering
  kb-status-badge.tsx pending / ready / failed pill
  routing-analytics.tsx  band mix, cost/latency stats, per-team table
lib/
  api.ts              typed fetch wrappers (credentials: "include")
  auth-context.tsx    session provider: status, user, org, refresh(), signOut()
  classes.ts          shared utility-class strings (theme tokens only)
  format.ts           date / short-id helpers
```

## Conventions

- Server components by default; `"use client"` only for interactive leaves.
- Never read secrets here — only `NEXT_PUBLIC_*` env vars reach the browser.
- No `org_id` in request bodies; the API derives it from the session cookie.
- Palette comes from `app/globals.css` (`surface`, `surface-2`, `ink`,
  `ink-soft`, `line`, `primary`); do not add a second palette or font stack.
- A `401` from any call means "no session": redirect to `/login`, do not retry blindly.

## Next steps

- Later: agent admin controls (users/teams), routing re-run button, analytics.
