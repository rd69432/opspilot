# OpsPilot Architecture Walkthrough

This guide explains the OpsPilot repository as it exists across Milestones 1-3. It is written for someone who is learning the system and also wants to be able to explain the implementation accurately in an interview.

## Milestone 3 Verification

The Next.js dashboard in `frontend/` provides authenticated ticket and runbook workspaces. Ticket triage uses a bearer-authenticated `fetch` request and incrementally parses SSE frames from a `ReadableStream`. The Live Triage & HITL drawer shows `classify` -> `retrieve` -> `draft_resolution` -> `human_review` -> `notify` progress and supports edit/approve/reject actions.

Real triage verification used `gemini-3.5-flash-lite` (`LLM_PROVIDER=gemini`). `LLM_PROVIDER=auto` can fall back to local fixtures for provider 404/429 responses, while `LLM_PROVIDER=fixture` forces local UI test behavior. Redis RAG verification retrieved matching runbook chunks and produced a runbook-grounded resolution. Ticket A edit/approve persisted `resolved` and n8n returned HTTP 200; Ticket B reject persisted `rejected` and did not invoke the approval webhook.

## 1. High-Level Architecture

OpsPilot is an asynchronous FastAPI application backed by PostgreSQL. PostgreSQL stores application data, runbook embeddings, and LangGraph checkpoints. The Gemini API supplies embeddings and chat completions. n8n is called after a user approves an incident resolution.

Redis is included in `docker-compose.yml`, but it is **not yet used by application code** in the current repository.

```text
+----------------------+       Bearer JWT       +----------------------+
| API client / Swagger | ---------------------> |      FastAPI         |
| (browser, curl,      | POST /runbooks/upload  | app/main.py          |
| future frontend)     | /tickets/triage SSE    | app.state.triage_graph|
+----------------------+                        +----------+-----------+
                                                               |
                                     +-------------------------+-------------------------+
                                     |                         |                         |
                                     v                         v                         v
                        +----------------------+  +----------------------+  +----------------------+
                        | Async SQLAlchemy     |  | LangGraph nodes      |  | Gemini API           |
                        | asyncpg              |  | classify -> retrieve |  | embeddings and       |
                        | core/db.py           |  | -> draft -> review   |  | chat completions     |
                        +----------+-----------+  +----------+-----------+  +----------+-----------+
                                   |                         |                         |
                                   |                         |                         |
                                   v                         v                         v
+------------------------------------------------ PostgreSQL 16 ------------------------------------------------+
| users | runbooks | runbook_chunks (VECTOR(1536) + HNSW cosine index) | tickets | LangGraph checkpoint tables |
+----------------------------------------------------------------------------------------------------------------+
                                                               |
                                                               | approved resolutions
                                                               v
                                                    +----------------------+
                                                    | n8n workflow         |
                                                    | N8N_WEBHOOK_URL      |
                                                    | $json.body payload   |
                                                    +----------------------+

+----------------------+
| Redis 7 container    |
| currently reserved;  |
| no application usage |
+----------------------+
```

The important runtime pattern is:

1. A JWT identifies the current user.
2. Protected routes use `get_current_user()` and receive a `UserResponse`.
3. SQL queries add `user_id` filters.
4. Runbook text becomes 1536-dimensional Gemini embeddings.
5. pgvector searches the user's chunks.
6. LangGraph persists ticket triage state in PostgreSQL.
7. `interrupt(...)` pauses for human approval.
8. `Command(resume=...)` resumes the checkpoint and continues with `notify`.
9. Approval sends an HTTP JSON webhook to n8n.

## 2. Repository and File Map

### Root files

- `docker-compose.yml` starts PostgreSQL 16 with pgvector, Redis 7, and n8n. PostgreSQL mounts `backend/db/init.sql` into Docker's initialization directory and uses a persistent `postgres_data` volume. n8n uses `n8n_data`; Redis has no volume in the current configuration.
- `.env.example` documents expected environment variables.
- `.env` contains the local environment values used by Pydantic settings. Keep this file secret and never commit real secrets.
- `README.md` provides setup instructions and a short API overview.
- `backend/requirements.txt` pins the FastAPI, SQLAlchemy, asyncpg, LangGraph, LangChain, Gemini/OpenAI-compatible client, pgvector, PDF, JWT, and SSE dependencies.
- `ARCHITECTURE_WALKTHROUGH.md` is this guide.

### `backend/app/main.py`

- `lifespan(app)` is the FastAPI application lifespan.
- It opens `AsyncPostgresSaver.from_conn_string(settings.LANGGRAPH_DB_URL)`.
- `await checkpointer.setup()` creates/updates LangGraph's PostgreSQL checkpoint tables.
- `app.state.triage_graph = build_triage_graph(checkpointer)` builds the graph once and stores it in the FastAPI application state.
- `app = FastAPI(title="OpsPilot", lifespan=lifespan)` creates the application.
- `include_router(...)` registers auth, runbook, and ticket routes.
- `health(db)` runs `SELECT 1` to verify PostgreSQL connectivity.

### `backend/app/core/config.py`

- `PROJECT_DIR` resolves the repository root from this file.
- `Settings` loads and validates environment values with Pydantic:
  - `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`
  - `DATABASE_URL`
  - `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `ACCESS_TOKEN_EXPIRE_MINUTES`
  - `GEMINI_API_KEY`
  - `N8N_WEBHOOK_URL`
- `LANGGRAPH_DB_URL` derives a plain `postgresql://` URL from `DATABASE_URL` by replacing `postgresql+asyncpg://`. The setting is a property, so it is computed from `DATABASE_URL` whenever it is read.
- `SettingsConfigDict` loads `.env` and ignores unrelated environment keys.

### `backend/app/core/db.py`

- `engine` is the async SQLAlchemy engine created with `create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)`. `asyncpg` performs non-blocking database I/O.
- `async_sessionmaker` is the session factory used by normal request dependencies and by nodes that open their own database session.
- `get_db()` yields a request-scoped `AsyncSession` and closes it after the request.

### `backend/app/core/security.py`

- `pwd_context` configures bcrypt password hashing.
- `hash_password(password)` creates a salted bcrypt hash.
- `verify_password(password, hashed_password)` verifies a submitted password.
- `create_access_token(subject)` creates a signed JWT whose `sub` is the user's UUID and whose `exp` is controlled by `ACCESS_TOKEN_EXPIRE_MINUTES`.
- `decode_access_token(token)` validates the JWT signature and expiry using `JWT_SECRET_KEY` and `JWT_ALGORITHM`.

### `backend/app/api/auth.py`

- `oauth2_scheme` reads the `Authorization: Bearer ...` header and advertises `/auth/login` in OpenAPI.
- `RegisterRequest`, `UserResponse`, and `TokenResponse` are Pydantic request/response schemas.
- `register(...)` inserts a user with a bcrypt password, rolls back on duplicate-email `IntegrityError`, and returns a generic conflict response.
- `login(...)` looks up email and password, then calls `create_access_token(str(user["id"]))`.
- `get_current_user(...)` is the protected-route authentication dependency:
  1. decode and validate the JWT,
  2. read `sub`,
  3. convert it to `UUID`,
  4. re-query `users`,
  5. return `UserResponse`.

Checking database existence on every protected request means deleting or revoking a user in the database is not bypassed by a still-valid JWT.

### `backend/app/api/runbooks.py`

- `RunbookResponse`, `SearchRequest`, and `SearchResult` are API schemas.
- `upload_runbook(...)` reads the upload, extracts text, chunks it, generates embeddings, creates a `Runbook`, flushes for its generated ID, creates `RunbookChunk` rows, and commits the complete transaction.
- `list_runbooks(...)` returns only `Runbook` rows whose `user_id` equals the authenticated user.
- `runbook_search(...)` passes the current user's ID into `search_runbooks(...)`.

### `backend/app/api/tickets.py`

- `TicketCreate`, `TicketUpdate`, `ApprovalRequest`, and `TicketResponse` are request/response schemas.
- `create_ticket(...)` creates an owned ticket with `status="open"`.
- `list_tickets(...)` starts from `Ticket.user_id == current_user.id`, and optionally adds a status filter.
- `get_ticket(...)` combines `Ticket.id == ticket_id` and `Ticket.user_id == current_user.id`.
- `triage_ticket(...)` starts or resumes the LangGraph run and returns `EventSourceResponse`.
- `approve_ticket(...)` validates that the ticket is owned and awaiting approval, then resumes LangGraph with `Command(resume=...)`.
- `update_ticket(...)` applies only fields included in the PATCH body.

### `backend/app/models/runbooks.py`

- `Base` is the SQLAlchemy declarative base.
- `Runbook` maps to `runbooks`: ID, owner `user_id`, title, filename, creation time, and a relationship to chunks.
- `RunbookChunk` maps to `runbook_chunks`: runbook ID, owner `user_id`, chunk index, text content, JSONB metadata, 1536-dimensional vector, and creation time.
- `metadata_` is the Python attribute name because `metadata` is reserved internally by SQLAlchemy; the database column remains `metadata`.

### `backend/app/models/tickets.py`

- `Ticket` maps to `tickets`: ID, owner `user_id`, title, description, severity, status, draft resolution, LangGraph thread ID, and timestamps.
- `updated_at` uses SQLAlchemy's `onupdate=func.now()` behavior for ORM updates.

### `backend/app/models/users.py`

- `User` maps to `users`: UUID, unique email, bcrypt `hashed_password`, optional full name, role, and creation time.
- The database role defaults to `engineer`.

### `backend/app/services/rag.py`

- `CHUNK_SIZE = 500` and `CHUNK_OVERLAP = 100` split runbooks in characters.
- `EMBEDDING_MODEL = "gemini-embedding-2"`.
- `gemini_client` is one reusable `AsyncOpenAI` client configured with Gemini's OpenAI-compatible endpoint.
- `extract_text(filename, data)` supports PDF, Markdown, and plain text.
- `split_text(text, chunk_size, overlap)` validates overlap and creates overlapping chunks.
- `generate_embeddings(texts)` returns ordered 1536-dimensional vectors.
- `search_runbooks(db, user_id, query, top_k)` embeds the query and performs tenant-filtered cosine-vector search.

### `backend/app/services/agent.py`

- `TriageState` is the LangGraph state schema.
- `Classification` is the Pydantic structured-output schema for severity and category.
- `llm` is `ChatOpenAI` pointed at Gemini's OpenAI-compatible endpoint; `gemini-2.5-flash-lite` is used and `max_retries=3` is configured.
- `classify(state)`, `retrieve(state)`, `draft_resolution(state)`, `human_review(state)`, and `notify(state)` are graph nodes.
- `build_triage_graph(checkpointer)` declares the directed graph and compile-time checkpoint integration.

### `backend/db/init.sql`

This SQL is mounted by Docker for first-time PostgreSQL initialization.

- Enables `vector` and `pgcrypto`.
- Creates `users`, `runbooks`, `runbook_chunks`, and `tickets` if absent.
- Creates the HNSW vector index and a plain index on `runbook_chunks.user_id`.
- LangGraph's own checkpoint tables are separate and are created later by `AsyncPostgresSaver.setup()`.

### Package `__init__.py` files

- `backend/app/api/__init__.py` is currently empty and marks the directory as a Python package.
- `backend/app/models/__init__.py` re-exports `Runbook`, `RunbookChunk`, `Ticket`, and `User`.
- `backend/app/services/__init__.py` re-exports RAG functions.
- `backend/app/__init__.py` is not in the repository snapshot but is not necessary to explain application behavior.

## 3. Database and Multi-Tenant Security

### Schema

```text
users
  id UUID primary key
  email unique
  hashed_password
  full_name
  role
  created_at

runbooks
  id UUID primary key
  user_id -> users.id
  title
  filename
  created_at

runbook_chunks
  id UUID primary key
  runbook_id -> runbooks.id
  user_id -> users.id
  chunk_index
  content
  metadata (JSONB)
  embedding VECTOR(1536)
  created_at

tickets
  id UUID primary key
  user_id -> users.id
  title
  description
  severity
  status
  draft_resolution
  langgraph_thread_id
  created_at
  updated_at
```

The foreign keys default to `ON DELETE CASCADE`, so deleting a user also removes its runbooks, chunks, and tickets.

### Runbook ingestion

`upload_runbook()` performs the following:

1. Checks that the uploaded bytes are non-empty.
2. Calls `extract_text()`:
   - PDF: `pypdf.PdfReader`
   - Markdown/text: UTF-8 decoding with replacement for invalid bytes
   - Unsupported format: `ValueError`
3. Normalizes extracted text with whitespace joining.
4. Calls `split_text()` using 500-character chunks with 100-character overlap.
5. Calls `generate_embeddings(chunks)`, which sends the list to Gemini with `dimensions=1536`.
6. Creates one `Runbook` row with `user_id=current_user.id`.
7. Flushes to obtain the runbook UUID.
8. Creates one `RunbookChunk` for every chunk and embedding, again assigning the owner's `user_id`.
9. Commits once, keeping runbook metadata and chunks atomic.

The overlap helps preserve a sentence or procedure that crosses a split boundary.

### pgvector and HNSW search

The vector column is:

```text
embedding VECTOR(1536)
```

Gemini query embeddings use the same dimensions. `search_runbooks()`:

1. Calls `generate_embeddings([query])`.
2. Builds cosine distance with `RunbookChunk.embedding.cosine_distance(query_embedding)`.
3. Adds `.where(RunbookChunk.user_id == user_id)`.
4. Joins `Runbook` to include its title.
5. Uses `.order_by(distance)` and `.limit(top_k)`.
6. Converts cosine distance to similarity as `1.0 - distance`.

The database index is:

```sql
CREATE INDEX runbook_chunks_embedding_hnsw_idx
ON runbook_chunks
USING hnsw (embedding vector_cosine_ops);
```

HNSW means Hierarchical Navigable Small World. It is an approximate nearest-neighbor index. It is usually much faster than comparing the query against every vector, at the cost of not guaranteeing a mathematically exact global top-K result. The separate `runbook_chunks_user_id_idx` helps PostgreSQL filter or manage user ownership efficiently. In SQL, a lower cosine distance means greater similarity.

### Tenant isolation

Tenant isolation is enforced with the authenticated UUID, not by trusting a client-supplied owner field.

- JWT `sub` becomes `user_id` in `get_current_user()`.
- Ticket and runbook endpoints use that current user ID.
- `RunbookChunk` stores both `runbook_id` and `user_id`.
- Upload assigns `user_id=current_user.id`.
- Runbook listing adds `.where(Runbook.user_id == current_user.id)`.
- Runbook search calls `search_runbooks(..., user_id=current_user.id)` and its SQL includes `.where(RunbookChunk.user_id == user_id)`.
- Ticket list, get, triage, approve, and PATCH operations include `Ticket.user_id == current_user.id`.
- Ticket creation assigns `user_id=current_user.id`.
- LangGraph thread IDs combine both identities: `"{current_user.id}:{ticket_id}"`.

This gives SQL-level isolation for resource reads and vector search. A user who guesses another tenant's UUID still cannot retrieve that row or chunk because the owner predicate remains part of the query.

One implementation detail to preserve: `notify()` currently loads the ticket using `Ticket.id == state["ticket_id"]` without another `user_id` predicate. In normal execution the ticket ID and composite LangGraph thread were established only by an owned ticket, and the approval endpoint has already checked ownership, so a normal request is tenant-safe. For defense in depth, a future change could also write `Ticket.id == state["ticket_id"], Ticket.user_id == state["user_id"]` in `notify()`. The route-level predicates and the graph thread namespace are the primary isolation mechanisms today.

## 4. End-to-End Ticket Triage Lifecycle

### Application startup

When Uvicorn enters `lifespan(app)`:

1. `Settings` has already loaded and validated `.env`.
2. FastAPI opens `AsyncPostgresSaver.from_conn_string(settings.LANGGRAPH_DB_URL)`.
3. `checkpointer.setup()` initializes LangGraph checkpoint infrastructure in PostgreSQL.
4. `build_triage_graph(checkpointer)` adds the five graph nodes and compiles it.
5. The graph is available as `request.app.state.triage_graph`.

#### Why `LANGGRAPH_DB_URL` is different

`DATABASE_URL` uses SQLAlchemy/asyncpg syntax:

```text
postgresql+asyncpg://...
```

`AsyncPostgresSaver` uses the `psycopg`-compatible PostgreSQL connection path:

```text
postgresql://...
```

`Settings.LANGGRAPH_DB_URL` replaces only the `postgresql+asyncpg://` prefix with `postgresql://`. The plain URL tells the LangGraph checkpointer that it must use a psycopg-compatible connection string, while the application database engine continues to use asyncpg.

The checkpointer is initialized in `lifespan`, not on every request, because its connection and graph should be reusable application state. The context manager closes it cleanly during FastAPI shutdown.

### A. `POST /tickets`

`create_ticket(...)` in `backend/app/api/tickets.py`:

1. Parses `TicketCreate`: `title` and optional `description`.
2. Resolves the JWT and gets `current_user`.
3. Creates `Ticket(user_id=current_user.id, title=..., description=..., status="open")`.
4. Commits and refreshes the row.
5. Returns `TicketResponse`.

The client receives a UUID and can then start triage.

### B. `POST /tickets/{ticket_id}/triage`

This endpoint in `triage_ticket(...)` performs SSE streaming.

1. It verifies that `(ticket_id, current_user.id)` identifies an owned ticket.
2. It creates `thread_id = f"{current_user.id}:{ticket_id}"`.
3. It saves that composite ID in `ticket.langgraph_thread_id` and commits.
4. It obtains `graph = request.app.state.triage_graph`.
5. It defines LangGraph config:

   ```python
   config = {"configurable": {"thread_id": thread_id}}
   ```

6. It builds `initial_state` with ticket data and the authenticated user's UUID.
7. It returns `EventSourceResponse(event_stream())`.

The composite thread ID is important: it namespaces the checkpoint by both tenant and ticket. It also becomes the value checked during approval.

`event_stream()` calls:

```python
graph.astream(initial_state, config=config, stream_mode="updates")
```

Each update has the shape `{node_name: node_output}`. The endpoint converts it into an SSE event:

```text
event: node_progress
data: {"node":"classify","output":{...}}
```

After streaming, `graph.aget_state(config)` reads the latest checkpoint. If `snapshot.next` contains `"human_review"`, that means the graph paused at or before the review node. The route changes the ticket status to `awaiting_approval`, saves severity/draft, and emits:

```text
event: interrupt
data: {"draft_resolution":"...","severity":"high"}
```

If no interrupt remains, it emits `complete`. Any exception becomes an `error` SSE event rather than hiding the failure.

### Graph node sequence

The graph compiled by `build_triage_graph()` is:

```text
START
  -> classify
  -> retrieve
  -> draft_resolution
  -> human_review
  -> notify
  -> END
```

#### `classify`

`classify(state)` constructs:

- a system message requesting valid JSON classification,
- a human message containing the title and description.

It uses `llm.with_structured_output(Classification)`. `Classification` requires `severity` and `category`:

- severity: `low`, `medium`, `high`, or `critical`
- category: a string

The result updates LangGraph state with `severity` and `category`.

#### `retrieve`

`retrieve(state)` opens its own `async_sessionmaker()` session. It calls:

```python
search_runbooks(
    db=db,
    user_id=state["user_id"],
    query=f"{state['title']}\n{state.get('description') or ''}",
    top_k=5,
)
```

This re-applies tenant isolation and returns up to five relevant chunks. The state field becomes `retrieved_context`.

#### `draft_resolution`

`draft_resolution(state)` assembles runbook titles and chunk content. If no chunk is available, it explicitly supplies `"No matching runbook context was found."`

It asks Gemini to generate a concise, step-by-step resolution grounded only in retrieved context and not to invent commands or procedures. The result is written to `draft_resolution`.

#### `human_review`

`human_review(state)` calls LangGraph's `interrupt(...)` with:

```python
{
    "draft_resolution": state["draft_resolution"],
    "severity": state["severity"],
}
```

`interrupt(...)` records a checkpoint and pauses graph execution at the human-review boundary. It does not run `notify` yet. The triage HTTP SSE stream can disconnect without losing state because the pause and state are stored in PostgreSQL.

On resume, `resumed` is the dictionary passed to `Command(resume=...)`. `approved` is `True` only when `resumed["approved"]` is a Boolean true value. `edited_resolution` may replace the draft:

- if approved and edited_resolution is a non-empty string, use that text,
- otherwise use the original draft.

The node returns `approved`, `draft_resolution`, and `final_note`.

### C. `POST /tickets/{ticket_id}/approve`

`approve_ticket(...)` validates in this order:

1. JWT and tenant-owned ticket lookup.
2. Ticket status is `awaiting_approval`.
3. `ticket.langgraph_thread_id` exists and equals `"{current_user.id}:{ticket_id}"`.

This prevents another route call from blindly resuming a graph for a ticket it does not own or a ticket that is not in the review state.

It then calls:

```python
await graph.ainvoke(
    Command(
        resume={
            "approved": data.approved,
            "edited_resolution": data.edited_resolution,
        }
    ),
    config=config,
)
```

`Command(resume=...)` tells LangGraph to wake the interrupted graph using the saved `thread_id`. The checkpoint supplies the previous state; the resume dictionary is delivered as the return value of `interrupt(...)`. Execution continues after `human_review` and enters `notify`.

### `notify`

`notify(state)`:

1. Loads the ticket by `state["ticket_id"]`.
2. If approved, sets status `"resolved"`; otherwise `"rejected"`.
3. Updates severity and draft resolution.
4. Commits.
5. If approved and `N8N_WEBHOOK_URL` is configured, builds and posts the n8n payload.
6. Logs HTTP errors as a warning instead of raising.

`notify` runs only after resume in this graph. A rejection resumes successfully too; it updates the ticket to `"rejected"` but does not send n8n.

## 5. n8n Webhook Automation

When an approval is processed and `settings.N8N_WEBHOOK_URL` is configured, `notify()` sends this exact JSON shape:

```json
{
  "ticket_id": "<UUID>",
  "user_id": "<UUID>",
  "title": "<ticket title>",
  "status": "resolved",
  "severity": "<low|medium|high|critical>",
  "category": "<classification category>",
  "resolution": "<approved draft or edited resolution>"
}
```

The HTTP call is:

```python
await client.post(settings.N8N_WEBHOOK_URL, json=payload)
```

It uses a 10-second `httpx.AsyncClient` timeout. `httpx.HTTPError` is caught and logged.

### n8n receiving the payload

For a typical n8n Webhook node configured to receive `POST` JSON, the incoming HTTP body is exposed below `$json.body`:

```text
{{$json.body.ticket_id}}
{{$json.body.user_id}}
{{$json.body.title}}
{{$json.body.status}}
{{$json.body.severity}}
{{$json.body.category}}
{{$json.body.resolution}}
```

The `$json.body` wrapper is n8n's representation of a body received by the Webhook node. It does not mean that OpsPilot sends a nested JSON key named `"body"`: the FastAPI payload is the JSON object shown above.

### Test URL versus production URL

The current `.env.example` and `N8N_WEBHOOK_URL` convention use a test URL:

```text
http://localhost:5678/webhook-test/opspilot-approved
```

- `/webhook-test/` is the listener n8n exposes while you are testing/editing the workflow and clicking **Listen for Test Event**.
- `/webhook/` is the production-style webhook route after the workflow is activated.
- In production, configure `N8N_WEBHOOK_URL` to the workflow's `/webhook/<path>` URL and ensure n8n and FastAPI can reach each other's hostnames.

## 6. Key Engineering Trade-Offs and Interview Talking Points

### Question 1: How does LangGraph checkpointing survive a connection drop or server restart?

**Grounded answer:** The triage graph is compiled with `AsyncPostgresSaver` in `lifespan(app)`. `Settings.LANGGRAPH_DB_URL` supplies the plain psycopg/`postgresql://` URL required by the checkpointer, while SQLAlchemy's normal database engine uses `postgresql+asyncpg://`.

The graph state is keyed by a composite `thread_id`:

```text
{current_user.id}:{ticket_id}
```

It is saved in `ticket.langgraph_thread_id`, and the approval route requires it to match. `human_review()` calls `interrupt(...)`, which stores the state and pauses before `notify()`. `POST /approve` later calls `graph.ainvoke(Command(resume=...), config={"configurable":{"thread_id":thread_id}})`, and LangGraph resumes the saved checkpoint.

A restart can recover the graph state because it is in PostgreSQL, not only in process memory. The trade-off is that each checkpoint write is database I/O and Postgres becomes a dependency for both application data and workflow state.

### Question 2: Why use HNSW rather than exact pgvector search?

**Grounded answer:** OpsPilot uses a 1536-dimensional `VECTOR(1536)` column and an HNSW index:

```sql
USING hnsw (embedding vector_cosine_ops)
```

Exact search can guarantee the nearest vectors by comparing the query to all eligible vectors, but the cost grows with corpus size. HNSW provides approximate nearest-neighbor search much faster by building a navigable graph. This is a strong fit for a runbook search prototype where recall and latency are more important than a mathematically exact top-K.

One code-specific limitation is that tenant filtering happens inside the vector query:

```python
.where(RunbookChunk.user_id == user_id)
```

An interviewer may ask whether the HNSW index is always selective: if a tenant has very few chunks, filtering after/around approximate index search can affect recall. A future production design could partition or index tenant-aware vectors. The current code prioritizes a simple, enforceable SQL tenant predicate.

### Question 3: Why SSE, and what does EventSourceResponse stream?

**Grounded answer:** `triage_ticket()` uses `EventSourceResponse` because triage has several observable stages and an external reviewer wait. `graph.astream(..., stream_mode="updates")` yields node output as each LangGraph node completes.

The event stream sends:

- `node_progress` for each node,
- `interrupt` with draft/severity after human review pauses,
- `complete` after no further graph step remains,
- `error` for exceptions.

This lets a client update its UI incrementally rather than waiting for the entire workflow. It is not an SSE response for token-by-token Gemini text: LangGraph update output is being converted to SSE events. The actual Gemini calls may still be waiting for completion before a node update is emitted.

The trade-off is that SSE is one-way, so approval is a separate `POST /tickets/{ticket_id}/approve` call.

### Question 4: Why is `max_retries=3` used, and what does it cover?

**Grounded answer:** `llm = ChatOpenAI(..., max_retries=3)` tells the LangChain/OpenAI-compatible client to retry transient Gemini API failures. This is useful for intermittent rate limits or temporary network/API errors.

The code does not implement a custom exponential backoff schedule or a token-bucket limiter around the call. The underlying library/runtime performs the retries. The trade-off is that a few temporary failures can recover automatically, but an overloaded or persistent API error can still take longer and consume multiple requests.

Additional production safeguards would be:

- custom rate-limit handling or a retry/backoff policy,
- provider quota monitoring,
- bounded concurrency,
- timeouts,
- and fallback behavior or a queue.

The code correctly makes at least a basic retry strategy explicit for both structured classification and draft generation because they share the same `llm`.

### Question 5: How does the code enforce multi-tenant isolation?

**Grounded answer:** Isolation starts with JWT authentication and `get_current_user()`, which validates the token and re-fetches the user. Resource queries then combine resource identity with `current_user.id`.

Examples include:

- `list_runbooks`: `Runbook.user_id == current_user.id`
- runbook search: `RunbookChunk.user_id == user_id`
- ticket get/triage/approve/PATCH: `Ticket.user_id == current_user.id`
- upload: explicit `Runbook.user_id` and `RunbookChunk.user_id`
- LangGraph: composite thread `"{current_user.id}:{ticket_id}"`

This is application and SQL-level isolation, not a database row-level-security policy. The owner predicate must be preserved in every future route and service query. The main hardening opportunity is to filter `notify()` by both ticket ID and `state["user_id"]`, as mentioned above.
