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
Provider switches default to `fake`, so no external API keys are needed for the Week 1 slice.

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
There is no admin dashboard yet (users, teams, KB) — those are later weeks.

## Layout

```
app/
  layout.tsx          root shell + AuthProvider
  page.tsx            protected inbox (401 -> /login)
  login/page.tsx      auth screen
  globals.css         Tailwind v4 import + design tokens via @theme
components/
  login-form.tsx      sign in / register (client)
  inbox.tsx           list + detail layout, team fetch, sign out
  ticket-composer.tsx create-ticket form
  ticket-list.tsx     status/limit filters + selectable rows
  ticket-detail-panel.tsx  body, messages, reply, close, agent controls
  ticket-status-badge.tsx  status pill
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

- Week 2: KB admin (`/admin/kb`) with upload + ingestion status.
- Later: agent admin controls (users/teams), routing re-run button, analytics.
