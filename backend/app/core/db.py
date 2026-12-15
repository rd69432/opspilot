from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings


# asyncpg allows FastAPI to wait for database I/O without blocking other requests.
engine = create_async_engine(settings.DATABASE_URL, pool_pre_ping=True)

async_sessionmaker = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncIterator[AsyncSession]:
    # The session is request-scoped: commits stay isolated and the session closes
    # automatically when the endpoint finishes or raises an exception.
    async with async_sessionmaker() as session:
        yield session
