# Authentication

Every endpoint except `/` and `/health` needs `Authorization: Bearer <token>`. The `sub` claim of the token is the
customer id; sessions belong to it, and anyone else gets a 404 for them.

## Two modes (`AUTH_MODE`)

| Mode | Tokens | Verified with | Use for |
|---|---|---|---|
| `supabase` | Issued by Supabase Auth when a person logs in | The project's **public** signing keys (`<SUPABASE_URL>/auth/v1/.well-known/jwks.json`), cached for an hour | Anything deployed or shared |
| `local` | HS256, signed with `AUTH_JWT_SECRET` | The same secret | Your own machine, tests, `curl` experiments |

If `AUTH_MODE` is not set, the backend uses `supabase` when `SUPABASE_URL` (or the frontend's `NEXT_PUBLIC_SUPABASE_URL`)
is set, otherwise `local`.

In `supabase` mode the backend holds no secret that can create tokens, so a leak of the backend's environment cannot be
used to impersonate a user. A token is accepted only if all of these hold: ES256 or RS256 signature from one of the
project's keys; `iss` is `<SUPABASE_URL>/auth/v1`; `aud` is `authenticated`; `role` is `authenticated`; `sub` and `exp`
are present and the token is unexpired. HS256 and `alg: none` tokens are always refused in this mode, which blocks the
"sign with the public key as a secret" attack.

If the key list can't be fetched the API answers **503** (not 401, and never "let it through").

## Switching authentication off (local only)

`AUTH_DISABLED=true` runs every request as `dev-user`. It is honoured **only** when `APP_ENV` is `local`, `dev`,
`development` or `test`:

- Anywhere else the backend **refuses to start**, and says why.
- If that check were ever bypassed, every request would get a 503 rather than access.

So copying your `.env` into a host's settings can't leave the API open. Never set `APP_ENV=local` on a deployment.

## Running locally

Simplest, no login:

    APP_ENV=local
    AUTH_DISABLED=true

With real logins (the Next.js frontend in `Frontend/`): leave `AUTH_MODE` unset and set `NEXT_PUBLIC_SUPABASE_URL`.
The Next.js server adds the logged-in user's Supabase **access token** as the bearer token when it forwards a request
(`Frontend/src/app/api/backend/[...path]/route.ts`); the browser never calls the backend directly.

With hand-made tokens (`curl` experiments, tests): set `AUTH_MODE=local` and `AUTH_JWT_SECRET`, and sign an HS256 token
with a `sub` and `exp`.

## Anonymous sign-ins (useful for a public demo)

Supabase can give a visitor a real, separate user id without an account (Authentication -> Sign In / Providers ->
"Allow anonymous sign-ins"). Their tokens have `is_anonymous: true` and are accepted like any other, so each visitor
gets their own private sessions with no signup. It is off by default; turning it on also means anyone can create
users, so pair it with rate limits and a spend cap.

## Settings summary

| Variable | Meaning |
|---|---|
| `AUTH_MODE` | `supabase` or `local` (default: by whether a Supabase URL is set) |
| `SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_URL` | Project URL: where the public keys are fetched |
| `AUTH_JWT_SECRET` | `local` mode only |
| `APP_ENV` | `local`/`dev`/`development`/`test` enables `AUTH_DISABLED`; anything else (or unset) does not |
| `AUTH_DISABLED` | `true` = no login, local environments only |
