from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import router as auth_router
from app.api.runbooks import router as runbooks_router
from app.api.tickets import router as tickets_router
from app.core.config import settings
from app.core.db import get_db
from app.services.agent import build_triage_graph


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncPostgresSaver.from_conn_string(settings.LANGGRAPH_DB_URL) as checkpointer:
        await checkpointer.setup()
        app.state.triage_graph = build_triage_graph(checkpointer)
        yield


# FastAPI registers each feature as an independent router; shared dependencies
# such as get_db and get_current_user keep authentication and sessions consistent.
app = FastAPI(title="OpsPilot", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)
app.include_router(runbooks_router)
app.include_router(tickets_router)


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
