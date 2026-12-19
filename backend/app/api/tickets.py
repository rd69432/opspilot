import json
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from app.api.auth import UserResponse, get_current_user
from app.core.db import get_db
from app.models.tickets import Ticket


router = APIRouter(prefix="/tickets", tags=["tickets"])


class TicketCreate(BaseModel):
    title: str = Field(min_length=1)
    description: str | None = None


class TicketUpdate(BaseModel):
    status: str | None = Field(default=None, min_length=1)
    severity: str | None = Field(default=None, min_length=1)
    draft_resolution: str | None = None


class ApprovalRequest(BaseModel):
    approved: bool
    edited_resolution: str | None = None


class TicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    title: str
    description: str | None
    severity: str | None
    status: str
    draft_resolution: str | None
    langgraph_thread_id: str | None
    created_at: datetime
    updated_at: datetime


@router.post("", response_model=TicketResponse, status_code=status.HTTP_201_CREATED)
async def create_ticket(
    data: TicketCreate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    ticket = Ticket(
        user_id=current_user.id,
        title=data.title,
        description=data.description,
        status="open",
    )
    db.add(ticket)
    await db.commit()
    await db.refresh(ticket)
    return TicketResponse.model_validate(ticket)


@router.get("", response_model=list[TicketResponse])
async def list_tickets(
    status_filter: str | None = Query(default=None, alias="status"),
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[TicketResponse]:
    # Start with the tenant boundary, then apply the optional status filter.
    statement = select(Ticket).where(Ticket.user_id == current_user.id)
    if status_filter is not None:
        statement = statement.where(Ticket.status == status_filter)

    statement = statement.order_by(Ticket.created_at.desc())
    result = await db.execute(statement)
    tickets = result.scalars().all()
    return [TicketResponse.model_validate(ticket) for ticket in tickets]


@router.get("/{ticket_id}", response_model=TicketResponse)
async def get_ticket(
    ticket_id: UUID,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    # Filtering by both IDs means a valid ticket UUID from another user is not
    # disclosed: the endpoint returns the same 404 as a missing ticket.
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.user_id == current_user.id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")
    return TicketResponse.model_validate(ticket)


@router.post("/{ticket_id}/triage")
async def triage_ticket(
    ticket_id: UUID,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.user_id == current_user.id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    thread_id = f"{current_user.id}:{ticket_id}"
    ticket.langgraph_thread_id = thread_id
    await db.commit()

    graph = request.app.state.triage_graph
    config = {"configurable": {"thread_id": thread_id}}
    initial_state = {
        "ticket_id": ticket.id,
        "user_id": current_user.id,
        "title": ticket.title,
        "description": ticket.description,
        "severity": None,
        "category": None,
        "retrieved_context": [],
        "draft_resolution": None,
        "approved": None,
        "final_note": None,
    }

    async def event_stream():
        try:
            async for event in graph.astream(
                initial_state,
                config=config,
                stream_mode="updates",
            ):
                for node_name, node_output in event.items():
                    if node_name == "__interrupt__":
                        node_name = "human_review"
                    yield {
                        "event": "node_progress",
                        "data": json.dumps(
                            {
                                "node": node_name,
                                "output": node_output,
                            },
                            default=str,
                        ),
                    }

            snapshot = await graph.aget_state(config)
            values = snapshot.values or {}
            interrupted = "human_review" in (snapshot.next or ())
            if interrupted:
                ticket.status = "awaiting_approval"
                ticket.severity = values.get("severity")
                ticket.draft_resolution = values.get("draft_resolution")
                await db.commit()
                yield {
                    "event": "interrupt",
                    "data": json.dumps(
                        {
                            "draft_resolution": values.get("draft_resolution"),
                            "severity": values.get("severity"),
                        },
                        default=str,
                    ),
                }
            else:
                yield {
                    "event": "complete",
                    "data": json.dumps(
                        {"status": ticket.status},
                        default=str,
                    ),
                }
        except Exception as exc:
            yield {
                "event": "error",
                "data": json.dumps({"detail": str(exc)}),
            }

    return EventSourceResponse(event_stream())


@router.post("/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: UUID,
    data: ApprovalRequest,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.user_id == current_user.id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    thread_id = f"{current_user.id}:{ticket_id}"
    if ticket.status != "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ticket is not awaiting approval",
        )
    if not ticket.langgraph_thread_id or ticket.langgraph_thread_id != thread_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ticket does not have the expected LangGraph thread",
        )

    ticket.langgraph_thread_id = thread_id
    await db.commit()

    graph = request.app.state.triage_graph
    config = {"configurable": {"thread_id": thread_id}}
    await graph.ainvoke(
        Command(
            resume={
                "approved": data.approved,
                "edited_resolution": data.edited_resolution,
            }
        ),
        config=config,
    )

    await db.refresh(ticket)
    return {
        "status": ticket.status,
        "draft_resolution": ticket.draft_resolution,
    }


@router.patch("/{ticket_id}", response_model=TicketResponse)
async def update_ticket(
    ticket_id: UUID,
    data: TicketUpdate,
    current_user: UserResponse = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TicketResponse:
    # Only fields present in the PATCH body are applied. This enables partial
    # updates without replacing unspecified ticket fields with null values.
    result = await db.execute(
        select(Ticket).where(
            Ticket.id == ticket_id,
            Ticket.user_id == current_user.id,
        )
    )
    ticket = result.scalar_one_or_none()
    if ticket is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ticket not found")

    updates = data.model_dump(exclude_unset=True)
    for field, value in updates.items():
        setattr(ticket, field, value)

    await db.commit()
    await db.refresh(ticket)
    return TicketResponse.model_validate(ticket)
