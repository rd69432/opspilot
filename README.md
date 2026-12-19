# OpsPilot

OpsPilot is an AI-assisted incident triage console for engineering teams. It combines a FastAPI backend, a Next.js dashboard, PostgreSQL with pgvector, LangGraph workflow checkpointing, and optional n8n notifications.

The current application supports:

- Account registration and login with JWT bearer authentication.
- User-scoped ticket creation, listing, detail views, and partial updates.
- Runbook upload for PDF, Markdown, and plain-text files.
- Gemini-powered embeddings and semantic runbook search.
- LangGraph ticket triage with classification, runbook retrieval, draft resolution, and human approval.
- Live Server-Sent Events (SSE) progress updates in the dashboard.
- Approval or rejection of a generated resolution, including editing before approval.
- Optional n8n webhook delivery when a resolution is approved.
- A dark-themed Next.js dashboard for tickets, runbooks, search, and live triage.

## Application flow

```text
Browser (Next.js dashboard)
        |
        | JSON, multipart uploads, JWT, SSE
        v
FastAPI
  |-- /auth       register and login
  |-- /tickets    ticket CRUD, triage stream, approval
  `-- /runbooks   upload, list, semantic search
        |
        +--> PostgreSQL 16 + pgvector
        |      users, tickets, runbooks, chunks, LangGraph checkpoints
        |
        +--> Gemini OpenAI-compatible API
        |      classification, draft resolution, embeddings
        |
        `--> n8n webhook (optional, approved tickets only)
```

When triage starts, the workflow runs:

```text
classify -> retrieve -> draft_resolution -> human_review -> notify
```

The workflow pauses at `human_review`. The dashboard receives the draft over SSE, and an operator can edit, approve, or reject it. Approval changes the ticket to `resolved` and can invoke n8n; rejection changes it to `rejected` without sending the approval webhook.

## Tech stack

| Area | Technology |
| --- | --- |
| Frontend | Next.js 16, React 19, TypeScript, Tailwind CSS 4 |
| Backend | FastAPI, Python, Pydantic, async SQLAlchemy |
| Database | PostgreSQL 16 with pgvector |
| Workflow | LangGraph with PostgreSQL checkpointing |
| AI | Gemini through the OpenAI-compatible API and LangChain |
| Embeddings | `gemini-embedding-2`, 1536 dimensions |
| Documents | `pypdf` for PDF extraction; UTF-8 Markdown/text parsing |
| Authentication | JWT bearer tokens and bcrypt password hashing |
| Local services | Docker Compose, PostgreSQL, Redis, and n8n |

## Project structure

```text
opspilot/
|-- backend/
|   |-- app/
|   |   |-- api/
|   |   |   |-- auth.py       # Registration, login, and JWT validation
|   |   |   |-- runbooks.py   # Upload, list, and semantic search
|   |   |   `-- tickets.py    # Ticket CRUD, SSE triage, and approval
|   |   |-- core/
|   |   |   |-- config.py     # Environment-backed settings
|   |   |   |-- db.py         # Async SQLAlchemy sessions
|   |   |   `-- security.py   # Password and JWT helpers
|   |   |-- models/           # SQLAlchemy models
|   |   |-- services/
|   |   |   |-- agent.py      # LangGraph triage workflow
|   |   |   `-- rag.py        # Extraction, chunking, embeddings, search
|   |   `-- main.py           # FastAPI app and router registration
|   |-- db/init.sql           # PostgreSQL and pgvector schema
|   `-- requirements.txt
|-- frontend/
|   |-- src/app/
|   |   |-- login/            # Sign-in page
|   |   |-- register/         # Account creation page
|   |   `-- page.tsx          # Authenticated operations dashboard
|   |-- src/lib/api.ts        # Typed API and SSE client
|   `-- package.json
|-- docker-compose.yml        # PostgreSQL, Redis, and n8n
|-- .env.example
`-- README.md
```

## Requirements

- Python 3.11+ recommended.
- Node.js 20+ and npm.
- Docker Desktop with Docker Compose.
- A Gemini API key for production-style AI triage and embeddings.

## Local setup

Run the following commands from the `opspilot` directory.

### 1. Configure environment variables

```powershell
Copy-Item .env.example .env
```

Set `GEMINI_API_KEY` in `.env`. Keep the PostgreSQL values consistent with `docker-compose.yml`.

`LLM_PROVIDER` controls triage behavior:

| Value | Behavior |
| --- | --- |
| `gemini` | Use Gemini for classification and draft generation. |
| `fixture` | Use deterministic local responses; useful for UI development without Gemini calls. |
| `auto` | Try Gemini, then fall back to the local fixture for supported provider errors. |

### 2. Start local services

```powershell
docker compose up -d
docker compose ps
```

This starts PostgreSQL + pgvector on `localhost:5432`, Redis on `localhost:6379`, and n8n on `localhost:5678`.

PostgreSQL is initialized from `backend/db/init.sql` on first database creation. The schema includes the `vector(1536)` column and HNSW cosine index used by runbook search.

### 3. Install and start the backend

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt

$env:PYTHONPATH="$PWD\backend"
python -m uvicorn app.main:app --app-dir backend --reload
```

The API runs at `http://127.0.0.1:8000`. Interactive API documentation is available at `http://127.0.0.1:8000/docs`.

### 4. Install and start the frontend

In a second terminal:

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:3000`, register an account, and sign in. The frontend defaults to `http://127.0.0.1:8000`; set `NEXT_PUBLIC_API_URL` if the backend runs elsewhere.

## API routes

All routes marked **JWT** require `Authorization: Bearer <access_token>`.

| Route | Method | Auth | Purpose |
| --- | --- | --- | --- |
| `/health` | `GET` | None | Check API and database connectivity. |
| `/auth/register` | `POST` | None | Create an account. |
| `/auth/login` | `POST` | None | Return a JWT access token. |
| `/runbooks/upload` | `POST` | JWT | Upload and embed a PDF, Markdown, or text runbook. |
| `/runbooks` | `GET` | JWT | List the current user's runbooks. |
| `/runbooks/search` | `POST` | JWT | Search the current user's runbook chunks semantically. |
| `/tickets` | `POST` | JWT | Create a ticket. |
| `/tickets` | `GET` | JWT | List tickets, optionally filtered by `status`. |
| `/tickets/{ticket_id}` | `GET` | JWT | Fetch one owned ticket. |
| `/tickets/{ticket_id}` | `PATCH` | JWT | Update ticket status, severity, or draft resolution. |
| `/tickets/{ticket_id}/triage` | `POST` | JWT | Start triage and stream node progress over SSE. |
| `/tickets/{ticket_id}/approve` | `POST` | JWT | Approve or reject the paused triage workflow. |

## RAG and security behavior

- Runbooks are extracted, normalized, and split into 500-character chunks with 100-character overlap.
- Chunk embeddings are stored as `VECTOR(1536)` and searched with cosine distance through pgvector.
- JWT identity is used as the owner for every ticket, runbook, and chunk query; clients cannot supply a different owner ID.
- LangGraph thread IDs use `{user_id}:{ticket_id}` and checkpoints are stored in PostgreSQL, allowing a paused review to resume after a process restart.
- Approved resolutions are sent to `N8N_WEBHOOK_URL` only when that variable is configured.

## Useful verification commands

```powershell
# Backend health check
Invoke-RestMethod http://127.0.0.1:8000/health

# Frontend lint and production build
cd frontend
npm run lint
npm run build
```

For API exploration, use the Swagger UI at `http://127.0.0.1:8000/docs`: register, log in, authorize with the returned bearer token, upload a runbook, create a ticket, and start triage.

## Current status

- [x] Authentication and user-scoped data access
- [x] Ticket CRUD and ticket detail workspace
- [x] Runbook ingestion and pgvector semantic search
- [x] LangGraph triage with PostgreSQL checkpointing
- [x] Human-in-the-loop approval and rejection
- [x] SSE triage progress in the Next.js dashboard
- [x] Optional n8n webhook notification for approved resolutions
- [x] Local fixture mode for frontend/workflow development
- [ ] Production deployment, observability, and horizontal scaling

## Additional documentation

- [Architecture walkthrough](ARCHITECTURE_WALKTHROUGH.md)
- [Git learning guide](GIT_LEARNING_GUIDE.md)
