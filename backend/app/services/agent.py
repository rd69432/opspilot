from typing import Literal, TypedDict
from uuid import UUID
import logging

import httpx
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel
from sqlalchemy import select

from app.core.config import settings
from app.core.db import async_sessionmaker
from app.models.tickets import Ticket
from app.services.rag import search_runbooks


logger = logging.getLogger(__name__)


class TriageState(TypedDict, total=False):
    ticket_id: UUID
    user_id: UUID
    title: str
    description: str | None
    severity: Literal["low", "medium", "high", "critical"] | None
    category: str | None
    retrieved_context: list[dict]
    draft_resolution: str | None
    approved: bool | None
    final_note: str | None


class Classification(BaseModel):
    severity: Literal["low", "medium", "high", "critical"]
    category: str


GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
GEMINI_MODEL = settings.GEMINI_MODEL
GEMINI_MAX_RETRIES = 3

llm = (
    ChatOpenAI(
        base_url=GEMINI_BASE_URL,
        api_key=settings.GEMINI_API_KEY,
        model=GEMINI_MODEL,
        max_retries=GEMINI_MAX_RETRIES,
    )
    if settings.llm_provider != "fixture"
    else None
)


def _is_provider_fallback_error(exc: Exception) -> bool:
    status_code = getattr(exc, "status_code", None)
    if status_code in {404, 429}:
        return True
    return "Error code: 404" in str(exc) or "Error code: 429" in str(exc)


def _fixture_classification(state: TriageState) -> Classification:
    text = f"{state['title']} {state.get('description') or ''}".lower()
    severity: Literal["low", "medium", "high", "critical"]
    if any(word in text for word in ("critical", "outage", "down", "unavailable")):
        severity = "critical"
    elif any(word in text for word in ("high", "urgent", "database")):
        severity = "high"
    elif any(word in text for word in ("slow", "warning", "degraded")):
        severity = "medium"
    else:
        severity = "low"
    return Classification(severity=severity, category="fixture-local-ui")


def _fixture_draft(state: TriageState) -> str:
    context = state.get("retrieved_context") or []
    if context:
        runbook = context[0]
        return (
            f"Local fixture resolution (Gemini bypass):\n"
            f"1. Review runbook '{runbook.get('runbook_title', 'Runbook')}'.\n"
            f"2. Follow its documented procedure for: {state['title']}.\n"
            f"3. Verify the incident is recovered and update the ticket."
        )
    return (
        "Local fixture resolution (Gemini bypass):\n"
        "1. Confirm the reported incident scope and affected system.\n"
        "2. Review the relevant runbooks and recent changes.\n"
        "3. Apply the documented recovery procedure and verify service health."
    )


async def classify(state: TriageState) -> dict:
    if settings.llm_provider == "fixture" or llm is None:
        result = _fixture_classification(state)
        return {"severity": result.severity, "category": result.category}

    classifier = llm.with_structured_output(Classification)
    try:
        result = await classifier.ainvoke(
            [
                SystemMessage(
                    content="Classify the incident. Return valid JSON with severity and category."
                ),
                HumanMessage(
                    content=(
                        f"Title: {state['title']}\n"
                        f"Description: {state.get('description') or 'No description provided.'}"
                    )
                ),
            ]
        )
    except Exception as exc:
        if settings.llm_provider != "auto" or not _is_provider_fallback_error(exc):
            raise
        logger.warning("Gemini classification unavailable (%s); using local fixture", exc)
        result = _fixture_classification(state)
    return {"severity": result.severity, "category": result.category}


async def retrieve(state: TriageState) -> dict:
    async with async_sessionmaker() as db:
        chunks = await search_runbooks(
            db=db,
            user_id=state["user_id"],
            query=f"{state['title']}\n{state.get('description') or ''}",
            top_k=5,
        )
    return {"retrieved_context": chunks}


async def draft_resolution(state: TriageState) -> dict:
    if settings.llm_provider == "fixture" or llm is None:
        return {"draft_resolution": _fixture_draft(state)}

    context = state.get("retrieved_context") or []
    context_text = "\n\n".join(
        f"[{row.get('runbook_title', 'Runbook')}] {row.get('content', '')}"
        for row in context
    ) or "No matching runbook context was found."

    try:
        response = await llm.ainvoke(
            [
                SystemMessage(
                    content=(
                        "Generate a concise, step-by-step incident resolution grounded only "
                        "in the provided runbook context. Do not invent commands or procedures."
                    )
                ),
                HumanMessage(
                    content=(
                        f"Title: {state['title']}\n"
                        f"Description: {state.get('description') or 'No description provided.'}\n"
                        f"Severity: {state.get('severity')}\n"
                        f"Category: {state.get('category')}\n\n"
                        f"Retrieved context:\n{context_text}"
                    )
                )
            ]
        )
    except Exception as exc:
        if settings.llm_provider != "auto" or not _is_provider_fallback_error(exc):
            raise
        logger.warning("Gemini draft unavailable (%s); using local fixture", exc)
        return {"draft_resolution": _fixture_draft(state)}
    return {"draft_resolution": str(response.content)}


async def human_review(state: TriageState) -> dict:
    resumed = interrupt(
        {
            "draft_resolution": state["draft_resolution"],
            "severity": state["severity"],
        }
    )

    approved = bool(resumed.get("approved")) if isinstance(resumed, dict) else False
    edited_resolution = (
        resumed.get("edited_resolution")
        if isinstance(resumed, dict)
        else None
    )
    resolution = (
        edited_resolution
        if approved and isinstance(edited_resolution, str) and edited_resolution.strip()
        else state["draft_resolution"]
    )
    return {
        "approved": approved,
        "draft_resolution": resolution,
        "final_note": "approved" if approved else "rejected",
    }


async def notify(state: TriageState) -> dict:
    async with async_sessionmaker() as db:
        ticket = await db.scalar(
            select(Ticket).where(
                Ticket.id == state["ticket_id"],
                Ticket.user_id == state["user_id"],
            )
        )
        if ticket is not None:
            if state.get("approved"):
                ticket.status = "resolved"
            else:
                ticket.status = "rejected"
            ticket.severity = state.get("severity")
            ticket.draft_resolution = state.get("draft_resolution")
            await db.commit()

    if state.get("approved") and settings.N8N_WEBHOOK_URL:
        payload = {
            "ticket_id": str(state["ticket_id"]),
            "user_id": str(state["user_id"]),
            "title": state["title"],
            "status": "resolved",
            "severity": state.get("severity"),
            "category": state.get("category"),
            "resolution": state.get("draft_resolution"),
        }
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.post(settings.N8N_WEBHOOK_URL, json=payload)
                logger.warning("N8N approval webhook status=%s", response.status_code)
        except httpx.HTTPError as exc:
            logger.warning("N8N webhook delivery failed: %s", exc)

    return {}


def build_triage_graph(checkpointer):
    builder = StateGraph(TriageState)
    builder.add_node("classify", classify)
    builder.add_node("retrieve", retrieve)
    builder.add_node("draft_resolution", draft_resolution)
    builder.add_node("human_review", human_review)
    builder.add_node("notify", notify)

    builder.add_edge(START, "classify")
    builder.add_edge("classify", "retrieve")
    builder.add_edge("retrieve", "draft_resolution")
    builder.add_edge("draft_resolution", "human_review")
    builder.add_edge("human_review", "notify")
    builder.add_edge("notify", END)

    return builder.compile(checkpointer=checkpointer)
