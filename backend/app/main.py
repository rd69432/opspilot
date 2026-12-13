from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import router as auth_router
from app.api.runbooks import router as runbooks_router
from app.api.tickets import router as tickets_router
from app.core.db import get_db


app = FastAPI(title="OpsPilot")
app.include_router(auth_router)
app.include_router(runbooks_router)
app.include_router(tickets_router)


@app.get("/health")
async def health(db: AsyncSession = Depends(get_db)):
    await db.execute(text("SELECT 1"))
    return {"status": "ok", "db": "connected"}
