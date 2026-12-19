from io import BytesIO
from pathlib import Path
from typing import Iterable
from uuid import UUID

from openai import AsyncOpenAI
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.runbooks import Runbook, RunbookChunk


CHUNK_SIZE = 500
CHUNK_OVERLAP = 100
EMBEDDING_MODEL = "gemini-embedding-2"

# One reusable async client preserves connection pooling across ingestion/search requests.
gemini_client = AsyncOpenAI(
    api_key=settings.GEMINI_API_KEY,
    base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
)


def extract_text(filename: str, data: bytes) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(BytesIO(data))
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    elif suffix in {".md", ".txt"}:
        text = data.decode("utf-8", errors="replace")
    else:
        raise ValueError("Unsupported file type. Upload a PDF, MD, or TXT file.")

    text = " ".join(text.split())
    if not text:
        raise ValueError("The uploaded file contains no extractable text.")
    return text


def split_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    # The overlap repeats boundary text in adjacent chunks, reducing context loss
    # when an important sentence or procedure is split across a chunk boundary.
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")
    if overlap < 0 or overlap >= chunk_size:
        raise ValueError("overlap must be non-negative and smaller than chunk_size")

    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(text):
            break
        start = end - overlap
    return chunks


async def generate_embeddings(texts: Iterable[str]) -> list[list[float]]:
    input_texts = list(texts)
    if not input_texts:
        return []

    # Gemini returns embedding data in the requested 1536-dimensional vector space,
    # which must match the RunbookChunk.embedding column and pgvector schema.
    response = await gemini_client.embeddings.create(
        model=EMBEDDING_MODEL,
        input=input_texts,
        dimensions=1536,
    )
    indexed_data = list(enumerate(response.data))
    ordered_data = sorted(
        indexed_data,
        key=lambda indexed_item: (
            indexed_item[1].index
            if isinstance(indexed_item[1].index, int)
            else indexed_item[0]
        ),
    )
    return [item.embedding for _, item in ordered_data]


async def search_runbooks(
    db: AsyncSession,
    user_id: UUID,
    query: str,
    top_k: int = 5,
) -> list[dict]:
    query_embedding = (await generate_embeddings([query]))[0]
    # <=> is pgvector's cosine-distance operator. Lower distance means greater
    # similarity, so sorting ascending returns the closest chunks.
    distance = RunbookChunk.embedding.cosine_distance(query_embedding).label("distance")

    statement = (
        select(
            RunbookChunk.content.label("content"),
            Runbook.title.label("title"),
            distance,
        )
        .join(Runbook, RunbookChunk.runbook_id == Runbook.id)
        # Tenant isolation belongs in SQL, so another user's chunks cannot enter
        # the candidate set even if application-layer logic changes later.
        .where(RunbookChunk.user_id == user_id)
        .where(Runbook.user_id == user_id)
        .order_by(distance)
        .limit(top_k)
    )
    result = await db.execute(statement)

    return [
        {
            "content": row.content,
            "runbook_title": row.title,
            "similarity": 1.0 - float(row.distance),
        }
        for row in result
    ]
