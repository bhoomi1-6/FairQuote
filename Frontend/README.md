# FairQuote frontend

Next.js (App Router, TypeScript, Tailwind). Login with Supabase Auth, a chat with the quote assistant, a "Confirm these
details" card for DVLA and document values, and a viewer for the generated policy document.

## How it fits together

```
browser ──▶ Next.js (this app) ──adds the user's token──▶ FastAPI backend ──▶ Postgres (Supabase)
```

- The browser only talks to this app. `src/app/api/backend/[...path]/route.ts` forwards a short allow-list of calls to the
  backend with the logged-in user's access token, so the backend address stays private and no CORS setup is needed.
- `src/proxy.ts` keeps the Supabase login fresh and sends visitors who are not logged in to `/login`.
- All data access is in the backend. The browser uses Supabase for login only.

## Setup

```bash
cp .env.example .env.local      # then fill it in
npm install
npm run dev                     # http://localhost:3000
```

| Variable | Where it comes from |
|---|---|
| `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | Supabase: Project Settings -> API (public values) |
| `BACKEND_URL` | Where FastAPI runs, e.g. `http://localhost:8000`. Server-only: never prefix it `NEXT_PUBLIC_` |

The backend must be running with `APP_ENV=local` in `../.env` for local development. See `../docs/AUTH.md`.

## Scripts

| Command | What it does |
|---|---|
| `npm run dev` | development server |
| `npm test` | unit and component tests (Vitest, offline: the backend is faked) |
| `npm run typecheck` | TypeScript |
| `npm run lint` | ESLint |
| `npm run build && npm start` | production build and server |

## Notes

- Uploads are limited to 4 MB: hosting platforms such as Vercel reject larger request bodies before they reach the app.
- Guest login needs "Allow anonymous sign-ins" switched on in Supabase (Authentication -> Sign In / Providers).
  Email sign-up sends a confirmation email by default.
