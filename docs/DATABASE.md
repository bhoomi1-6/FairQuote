# Database

FairQuote stores sessions, intake answers, messages and generated policy documents in **Postgres** (Supabase)
in production and in a **SQLite** file for local development and tests. The code is the same for both.

## Which database is used

| Situation | Database |
|---|---|
| `DATABASE_URL` is set in `.env` / the environment | Postgres |
| `DATABASE_URL` is empty or missing | local SQLite file `data/sessions.db` (`SESSION_DB_PATH` to change) |
| A store is given an explicit file path (tests) | SQLite at that path |

## Setting up Supabase

1. Supabase dashboard -> **Connect** -> **Session pooler** -> copy the URI.
2. In `.env`: `DATABASE_URL=postgresql://postgres.<ref>:<password>@<region>.pooler.supabase.com:5432/postgres`.
   Replace the `[YOUR-PASSWORD]` placeholder **including the square brackets**. URL-encode special characters in the password.
3. Create the tables: from `underwriting-agentic-service/`, run `alembic upgrade head`.

Use the *session pooler* (IPv4, supports migrations). The transaction pooler (port 6543) also works for the app: the
connection is configured without prepared statements.

## Security model

Only the backend talks to the database. The browser uses Supabase for login only.

- Migration `0002` turns on **row-level security with no policies** on every table, and revokes the `anon` and
  `authenticated` roles' privileges. Supabase's public REST API therefore reads and writes nothing here.
- The backend connects with the database owner role, which bypasses row-level security, so it is unaffected.
- Never put the database URL or the Supabase *secret/service_role* key in a variable starting with `NEXT_PUBLIC_`.

## Changing the schema

1. Edit `src/db/tables.py`.
2. `alembic revision --autogenerate -m "what changed"`, read the generated file, then `alembic upgrade head`.
3. `alembic check` must report "No new upgrade operations detected".

## Tests

- `pytest` runs on SQLite. It blanks `DATABASE_URL` first, so it can never touch a real database.
- To run the whole suite on a real Postgres (use a scratch database, never production):

  ```
  TEST_DATABASE_URL=postgresql+psycopg://user@localhost:5432/scratch FAIRQUOTE_TEST_DB=postgres pytest
  ```

  It builds a uniquely named schema from the Alembic migrations, empties the tables before each test and drops the
  schema afterwards. Setting only `TEST_DATABASE_URL` also runs the Postgres-only tests (RLS, jsonb, migrations).

## Notes

- Timestamps are epoch seconds (double precision), unchanged from the SQLite version.
- Session and intake data hold personal information: set a retention policy before real customers use it.
- An old-format SQLite file from before this change is moved aside (`*.legacy-<timestamp>`), never deleted.
