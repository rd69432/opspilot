from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.api.auth import UserResponse
from app.core.db import get_db
from app.models.runbooks import Runbook, RunbookChunk
from app.services.rag import extract_text, generate_embeddings, search_runbooks, split_text


router = APIRouter(prefix="/runbooks", tags=["runbooks"])


class RunbookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    filename: str
    created_at: datetime


class SearchRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=5, ge=1, le=50)


class SearchResult(BaseModel):
    content: str
    runbook_title: str
    similarity: float


@router.post("/upload", response_model=RunbookResponse, status_code=status.HTTP_201_CREATED)
async def upload_runbook(
    title: str = Form(min_length=1),
    file: UploadFile = File(...),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> RunbookResponse:
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    # Keep extraction, parsing, and text conversion separate from database writes
    # so invalid files or extraction failures do not create partial runbooks.
    try:
        text = extract_text(file.filename or "", data)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    chunks = split_text(text)
    embeddings = await generate_embeddings(chunks)

    # Flush only assigns IDs and prepares the transaction; the later commit
    # persists the runbook and every chunk as one database transaction.
    runbook = Runbook(
        user_id=current_user.id,
        title=title,
        filename=file.filename or "unnamed",
    )
    db.add(runbook)
    await db.flush()

    for index, (chunk, embedding) in enumerate(zip(chunks, embeddings, strict=True)):
        db.add(
            RunbookChunk(
                runbook_id=runbook.id,
                user_id=current_user.id,
                chunk_index=index,
                content=chunk,
                metadata_={"chunk_index": index, "filename": runbook.filename},
                embedding=embedding,
            )
        )

    await db.commit()
    await db.refresh(runbook)
    return RunbookResponse.model_validate(runbook)


@router.get("", response_model=list[RunbookResponse])
async def list_runbooks(
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[RunbookResponse]:
    statement = (
        select(Runbook)
        .where(Runbook.user_id == current_user.id)
        .order_by(Runbook.created_at.desc())
    )
    result = await db.execute(statement)
    return [RunbookResponse.model_validate(runbook) for runbook in result.scalars().all()]


@router.post("/search", response_model=list[SearchResult])
async def runbook_search(
    request: SearchRequest,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SearchResult]:
    rows = await search_runbooks(
        db=db,
        user_id=current_user.id,
        query=request.query,
        top_k=request.top_k,
    )
    return [SearchResult(**row) for row in rows]
