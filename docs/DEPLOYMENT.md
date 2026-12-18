# Deploying the demo (free tiers only)

Frontend on **Vercel**, backend on **Render**, database and logins on **Supabase**. The browser only ever talks to the
Vercel app; its server side (`/api/backend/...`) calls Render. So the backend needs no CORS setup.

This is for a live demo to a few named people, not public traffic. See "Limits" below.

## 1. Before you deploy

- Supabase migrations are current: `cd underwriting-agentic-service && venv/bin/alembic upgrade head` (the backend also runs this at start).
- Supabase -> Authentication: turn **off** "Allow new users to sign up" and create one account per reviewer (Users -> Add user).
  There is no guest sign-in, so only people you create can get in.
- AWS: use a **separate IAM user** for the deployment, allowed only the Bedrock, AgentCore Memory, Knowledge Base and Lambda
  actions the app uses. Do not reuse your admin keys. Add an AWS **budget alert** (Billing -> Budgets) at a few dollars.

## 2. Backend on Render

1. render.com -> New -> **Blueprint** -> pick this repo (branch `main`). It reads `render.yaml`.
2. Fill in the variables marked `sync: false`: `DATABASE_URL` (Supabase *session pooler* URL), `NEXT_PUBLIC_SUPABASE_URL`,
   `GEMINI_API_KEY`, the AWS values, `MEM_ID`, `KNOWLEDGE_BASE_ID`, `LAMBDA_ARN`, `LANDING_AI_API_KEY`.
3. Do not set `APP_ENV` or `AUTH_DISABLED`. With `AUTH_DISABLED=true` outside a local environment the backend refuses to start.
4. When it is live, open `https://<service>.onrender.com/health`. It should answer `{"status":"healthy"}`.

## 3. Frontend on Vercel

1. vercel.com -> Add New Project -> this repo, **Root Directory = `Frontend`**.
2. Environment variables: `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` and
   `BACKEND_URL=https://<service>.onrender.com`. Never add the Supabase secret / service-role key.
3. Supabase -> Authentication -> URL Configuration: set **Site URL** to the Vercel address and add it to **Redirect URLs**.

## 4. Check it

Sign in with a reviewer account, start a conversation, send a message, delete the conversation. Then
`venv/bin/python scripts/show_agentcore_memory.py` (locally) should show the deleted conversation with 0 events.

## Limits and what to expect

- **Cold start.** Render's free service sleeps after ~15 minutes without traffic and takes about a minute to wake. The first
  request after a pause can fail or time out; warn reviewers, or open the site yourself a minute before a demo.
- **Memory.** The free instance has 512 MB. If the logs show the service being restarted for memory, that is why.
- **One instance only.** The "one message at a time per conversation" lock lives in the process, so never scale this to more than one instance.
- **`DAILY_MESSAGE_LIMIT`** (default 40 in `render.yaml`) caps each user's messages per rolling 24 hours (HTTP 429 with a message). Set it to `0` to remove the cap.
  It counts stored messages, so deleting a conversation gives that user their messages back.
- **`UPLOADS_ENABLED=false`** switches off document upload (LandingAI credits). Set `true` to demo it.
- **Gemini free tier** has its own rate limits; on the free model a burst of messages can return the "AI service is busy" notice.
- Free-tier logs are short-lived. Use `scripts/show_intake.py` and the Supabase table editor to look at data.
