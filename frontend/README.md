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

The backend must be running on <http://localhost:8000> (`uvicorn app.main:app --reload`).

## Layout

```
app/
  layout.tsx      root shell + metadata
  page.tsx        routing preview (Week 0 spike)
  globals.css     Tailwind v4 import + design tokens via @theme
components/
  ticket-intake.tsx   client component: form -> POST /api/v1/route/preview
lib/
  api.ts          typed fetch wrappers (NEXT_PUBLIC_API_URL)
```

## Next steps

- Week 1: auth pages + agent inbox (`/inbox`), TanStack Query, shadcn/ui.
- Week 2: KB admin (`/admin/kb`) with upload + ingestion status.
- Add `components/ui/` when shadcn/ui is initialised (`npx shadcn@latest init`).

## Conventions

- Server components by default; `"use client"` only for interactive leaves.
- Never read secrets here — only `NEXT_PUBLIC_*` env vars reach the browser.
- No `org_id` in request bodies; the API derives it from the session cookie.
