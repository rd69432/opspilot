# OpsPilot

## Project Overview

OpsPilot is a multi-tenant AI Incident and Support Triage Platform that helps engineering teams organize operational tickets and search uploaded technical runbooks. It provides authenticated ticket management and retrieval-augmented runbook search so responders can find relevant incident procedures quickly.

The platform uses pgvector for semantic search over runbook chunks and Gemini embeddings to match natural-language questions with relevant documentation. Data access is scoped to the authenticated user's `user_id`.

## Tech Stack

| Area | Technology |
|---|---|
| Backend | FastAPI, async SQLAlchemy, Pydantic |
| Database | PostgreSQL 16, pgvector, HNSW cosine index |
| Async Database Driver | asyncpg |
| AI and Embeddings | Gemini API through the OpenAI-compatible SDK (`gemini-embedding-2`) |
| Document Processing | `pypdf` for PDF extraction; Markdown and plain-text decoding |
| Authentication | JWT bearer tokens and bcrypt password hashing |
| Infrastructure | Docker Compose, PostgreSQL, Redis |

## Architecture & Folder Structure

```text
Client
  |
  | HTTP / Bearer JWT
  v
FastAPI
  |-- /auth/*        Register and login; issue JWT
  |-- /runbooks/*    JWT authentication, extraction, chunking, embeddings, search
  `-- /tickets/*     JWT authentication and user-scoped ticket CRUD
          |
          | Async SQLAlchemy / asyncpg
          v
PostgreSQL 16 + pgvector
  |-- users
  |-- runbooks
  |-- runbook_chunks
  `-- tickets

Runbook Upload/Search
  |
  `-- Gemini Embeddings API (gemini-embedding-2, 1536 dimensions)
```

```text
opspilot/
|-- backend/
|   |-- app/
|   |   |-- api/
|   |   |   |-- auth.py       # Registration, login, and JWT validation
|   |   |   |-- runbooks.py   # Runbook upload, list, and search endpoints
|   |   |   `-- tickets.py    # Ticket CRUD endpoints
|   |   |-- core/
|   |   |   |-- config.py     # Environment-based Pydantic settings
|   |   |   |-- db.py         # Async SQLAlchemy engine and sessions
|   |   |   `-- security.py   # bcrypt and JWT helpers
|   |   |-- models/
|   |   |   |-- runbooks.py   # Runbook and RunbookChunk ORM models
|   |   |   `-- tickets.py    # Ticket ORM model
|   |   |-- services/
|   |   |   `-- rag.py        # Extraction, chunking, embeddings, and pgvector search
|   |   `-- main.py           # FastAPI application and router registration
|   |-- db/
|   |   `-- init.sql          # PostgreSQL schema and vector index
|   `-- requirements.txt
|-- docker-compose.yml         # PostgreSQL + pgvector and Redis
|-- .env.example
`-- README.md
```

## API Endpoints

| Route | Method | Authentication | Purpose |
|---|---|---|---|
| `/health` | `GET` | No | Verify API availability and PostgreSQL connectivity |
| `/auth/register` | `POST` | No | Register a user with email and password |
| `/auth/login` | `POST` | No | Return a JWT bearer token |
| `/runbooks/upload` | `POST` | Bearer JWT | Upload a PDF, Markdown, or text runbook |
| `/runbooks` | `GET` | Bearer JWT | List the authenticated user's runbooks |
| `/runbooks/search` | `POST` | Bearer JWT | Search the user's runbook chunks by semantic similarity |
| `/tickets` | `POST` | Bearer JWT | Create a ticket |
| `/tickets` | `GET` | Bearer JWT | List the user's tickets, optionally filtered by `status` |
| `/tickets/{ticket_id}` | `GET` | Bearer JWT | Get one owned ticket |
| `/tickets/{ticket_id}` | `PATCH` | Bearer JWT | Update ticket status, severity, or draft resolution |

## Local Setup

### 1. Clone the repository

```powershell
git clone https://github.com/rd69432/opspilot.git
cd opspilot
```

### 2. Configure environment variables

```powershell
Copy-Item .env.example .env
```

Set `GEMINI_API_KEY` in `.env`. For local development, keep the PostgreSQL, JWT, and database values consistent with `docker-compose.yml`.

### 3. Start PostgreSQL and Redis

```powershell
docker compose up -d
docker compose ps
```

The PostgreSQL container is initialized from `backend/db/init.sql`, including the pgvector extension and HNSW cosine index.

### 4. Create a virtual environment

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

### 5. Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r backend\requirements.txt
```

### 6. Start the API

```powershell
$env:PYTHONPATH="$PWD\backend"
python -m uvicorn app.main:app --app-dir backend --reload
```

The API will be available at `http://127.0.0.1:8000`.

### 7. Test through Swagger

Open `http://127.0.0.1:8000/docs`.

1. Register a user with `POST /auth/register`.
2. Log in with `POST /auth/login`.
3. Copy the returned `access_token`.
4. Use **Authorize** and enter `Bearer <access_token>`.
5. Upload a runbook or create a ticket.
6. Search runbooks with a request such as:

```json
{
  "query": "How do I recover PostgreSQL?",
  "top_k": 5
}
```

## Key Engineering Decisions

- Every runbook, chunk, ticket, and ownership lookup is scoped to `user_id`, preventing cross-user data access.
- Runbook embeddings are stored as `VECTOR(1536)` in PostgreSQL, with an HNSW cosine index for approximate nearest-neighbor retrieval.
- Async SQLAlchemy and `asyncpg` keep database I/O non-blocking within FastAPI's async event loop.
- Pydantic settings load and validate database, JWT, and Gemini configuration from environment variables and `.env`.

## Learning Resources

- [Git Learning Guide](GIT_LEARNING_GUIDE.md)

## Roadmap

- [x] Milestone 1: Authentication, tickets, runbook ingestion, and pgvector retrieval
- [x] Milestone 2: LangGraph incident triage agent and n8n workflow automation
- [x] Milestone 3: Next.js + Tailwind dashboard
- [ ] Milestone 4: Production-oriented Docker and Redis scaling

## Milestone 3 Verification

- `frontend/` provides an authenticated Next.js dashboard for ticket and runbook workspaces.
- Dashboard/API integration uses bearer-authenticated `fetch` calls and a `ReadableStream` SSE client for ticket triage.
- The Live Triage & HITL drawer displays node progress and supports edited approval or rejection.
- Real triage verification used `gemini-3.5-flash-lite`. `LLM_PROVIDER=auto|fixture` provides optional local fallback behavior; `gemini` remains the default.
- RAG verification retrieved Redis eviction runbook chunks and grounded the generated resolution in that runbook.
- Ticket A verification: edit + approve persisted `resolved` and delivered n8n webhook HTTP 200.
- Ticket B verification: reject persisted `rejected` and did not invoke the approval webhook.
