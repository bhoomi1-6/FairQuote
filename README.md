# FairQuote: Agentic AI Underwriting System

A car insurance quoting app that works as one conversation: it collects the customer's details, prices the policy, and generates a policy document. The language model handles the conversation; validation, pricing and access control are done in code.

## Table of Contents
1. [Problem](#problem)
2. [Features](#features)
3. [Architecture](#architecture)
4. [Tech Stack](#tech-stack)
5. [Setup](#setup)
6. [Testing](#testing)
7. [API Endpoints](#api-endpoints)
8. [Scope and Limitations](#scope-and-limitations)
9. [Roadmap](#roadmap)

---

## Problem

Getting car insurance usually means long forms, repeated document uploads, and a price nobody explains. FairQuote replaces the form with a chat, and produces a premium that can be traced back to specific rules.

---

## Features

- **Conversational intake** that asks for everything still missing, grouped in one message
- **Saved conversations** in a sidebar: each card shows the first message and when it started, with a delete button (up to 5 per user)
- **Document extraction** from a driving licence or vehicle document using Landing AI
- **Vehicle lookup** by registration number through AWS Lambda (mock DVLA data)
- **Customer confirmation** of any value that came from a lookup or a document, before it is used
- **Deterministic pricing**: the same inputs always give the same risk score and premium
- **Policy generation** with RAG over policy documents, retrieving the clauses that apply to the customer's cover, usage and age
- **User accounts** with Supabase Auth; each user can only see their own sessions
- **Failure handling**: model retries, a per-message deadline, and rollback of failed turns

---

## Architecture

```mermaid
flowchart LR
    B[Browser] --> N[Next.js<br/>login + proxy]
    N -->|user's access token| F[FastAPI]
    N -.->|login| S[Supabase Auth]
    F --> O[Orchestrator agent]
    O --> I[Intake agent]
    O --> G{{Validation gate}}
    O --> P[Pricing agent]
    O --> C[Policy agent]
    I --> L[DVLA lookup<br/>AWS Lambda]
    F --> D[Landing AI<br/>document extraction]
    P --> E[Deterministic<br/>pricing engine]
    C --> K[Bedrock<br/>Knowledge Base]
    F --> DB[(Postgres<br/>Supabase)]
    O --> M[AgentCore Memory]
```

### How a quote happens

1. **Intake.** The intake agent collects driver, vehicle and cover details. Each value is validated in code and must be supported by something the customer typed. DVLA and document values stay pending until the customer confirms them in the app.
2. **Validation gate.** `finalise_intake` validates the complete record. Pricing and policy generation refuse to run until it passes.
3. **Pricing.** The pricing agent calls a rule-based engine that reads the validated record from the database. The model explains the price but does not calculate it.
4. **Policy.** The policy agent retrieves the relevant clauses and writes the document. The backend stores it and serves it directly, and marks it stale if the customer's details change.

---

## Tech Stack

| Component | Technology |
|-----------|-----------|
| **Frontend** | Next.js 16, React 19, TypeScript, Tailwind CSS |
| **Backend** | Python, FastAPI, Uvicorn |
| **Agents** | Strands Agents |
| **LLM** | Google Gemini or Claude on AWS Bedrock (set by `MODEL_PROVIDER`) |
| **Database** | Postgres on Supabase (SQLite locally), SQLAlchemy, Alembic |
| **Auth** | Supabase Auth, JWTs verified with the project's public keys |
| **Conversation memory** | Bedrock AgentCore Memory |
| **RAG** | Bedrock Knowledge Bases |
| **Document processing** | Landing AI |
| **Vehicle lookup** | AWS Lambda |
| **Testing** | pytest, Vitest, React Testing Library |

---

## Setup

### Prerequisites
- Python 3.11+
- Node.js 22+
- A Supabase project
- An AWS account (Lambda, Bedrock Knowledge Base, AgentCore Memory)
- A Gemini API key or Bedrock model access
- A Landing AI API key, for document uploads

### 1. Clone and configure

```bash
git clone https://github.com/bhoomi1-6/FairQuote.git
cd FairQuote
cp .env.example .env
cp Frontend/.env.example Frontend/.env.local
```

Fill in both files. Each variable is described in the example files. For more detail see [docs/DATABASE.md](docs/DATABASE.md) and [docs/AUTH.md](docs/AUTH.md).

### 2. Backend

```bash
cd underwriting-agentic-service
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt

alembic upgrade head            # creates the tables in Postgres
uvicorn main:app --port 8000
```

Leave `DATABASE_URL` empty to use a local SQLite file, and skip the `alembic` step.

### 3. Frontend

In a second terminal:

```bash
cd Frontend
npm ci
npm run dev
```

Open http://localhost:3000. To sign in, create a user in Supabase (Authentication → Users), or enable anonymous sign-ins to use **Continue as guest**.

---

## Testing

Both suites run offline, with no calls to the model, AWS or Landing AI.

```bash
# Backend
cd underwriting-agentic-service
pytest

# Frontend
cd Frontend
npm test
npm run lint
npm run typecheck
```

The backend suite uses SQLite by default and can also run against a scratch Postgres; see [docs/DATABASE.md](docs/DATABASE.md#tests).

---

## API Endpoints

**Base URL**: `http://localhost:8000`. All endpoints except `/` and `/health` require `Authorization: Bearer <token>`.

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Health check |
| `GET` | `/sessions` | The caller's conversations, newest first, with the first message of each |
| `POST` | `/sessions/create` | Start a conversation. Returns an unused one if they already have it; `409` at the limit (5) |
| `GET` | `/sessions/count` | Number of registered sessions |
| `GET` | `/sessions/{id}/status` | Session status, including whether a message is in progress |
| `GET` | `/sessions/{id}/history` | Conversation history |
| `DELETE` | `/sessions/{id}` | Delete a conversation: its database rows and its messages in AgentCore Memory |
| `POST` | `/chat` | Send a message: `{"session_id": "...", "message": "..."}` |
| `POST` | `/chat/upload` | Send a message with a PDF, PNG or JPEG (multipart) |
| `GET` | `/sessions/{id}/intake/pending` | Lookup and document values awaiting confirmation |
| `POST` | `/sessions/{id}/intake/confirm` | Confirm or correct pending values |
| `GET` | `/sessions/{id}/policy` | The generated policy document (`?format=markdown` to download) |

Request and response details: [intake confirmation](docs/INTAKE_CONFIRMATION_API.md), [policy document](docs/POLICY_DOCUMENT_API.md).

---

## Scope and Limitations

This is a portfolio project and does not sell insurance.

- The DVLA lookup is a mock backed by static sample data.
- Risk weights and premiums are hand-set for demonstration and are not calibrated against claims data.
- There is no systematic evaluation of the LLM's behaviour yet; the automated tests cover the code around it.
- The per-session message lock is in memory, so the backend is designed to run as a single instance.

---

## Roadmap

- Deploy the backend (Render) and frontend (Vercel), with rate limits for a public demo
- LLM evaluation set for intake extraction, routing and explanations
- Request tracing and cost monitoring
- Streaming responses
- Human review for referred or unusual cases

---

## License

MIT License
