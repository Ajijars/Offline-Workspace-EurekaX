"""
Conversation History Router — persistent chat history API.

Endpoints:
    GET    /api/conversations           — List conversations for current user
    POST   /api/conversations           — Create a new conversation
    GET    /api/conversations/{id}      — Get conversation with messages
    PUT    /api/conversations/{id}      — Update conversation title
    DELETE /api/conversations/{id}      — Delete conversation
    POST   /api/conversations/{id}/msg  — Add a message
    GET    /api/conversations/stats     — Get conversation statistics
"""

import logging
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import User
from app.services.conversation_service import conversation_service

logger = logging.getLogger(__name__)

conversation_router = APIRouter(prefix="/api/conversations", tags=["Conversations"])


# ── Schemas ──

class CreateConversationRequest(BaseModel):
    title: str = Field(default="New Conversation", max_length=500)
    mode: str = Field(default="chat", pattern="^(chat|rag|agent)$")
    model: Optional[str] = None


class UpdateConversationRequest(BaseModel):
    title: str = Field(..., min_length=1, max_length=500)


class AddMessageRequest(BaseModel):
    # Disallow client-supplied "system" role to prevent system-prompt injection via persisted history.
    role: str = Field(..., pattern="^(user|assistant)$")
    content: str = Field(..., min_length=1, max_length=100_000)
    mode: Optional[str] = Field(default=None, pattern="^(chat|rag|agent)$")
    model: Optional[str] = Field(default=None, max_length=200)
    metadata: Optional[dict] = None


class ArchiveConversationRequest(BaseModel):
    archived: bool = True


# ── Endpoints ──

@conversation_router.get("/stats")
async def get_stats(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get conversation stats for the current user."""
    return await conversation_service.get_stats(db, user.id)


@conversation_router.get("")
async def list_conversations(
    q: Optional[str] = None,
    include_archived: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List or search conversations for the current user, newest first."""
    if q and q.strip():
        convos = await conversation_service.search_for_user(
            db, user.id, q, include_archived=include_archived, limit=limit
        )
    else:
        convos = await conversation_service.list_for_user(
            db, user.id, limit=limit, include_archived=include_archived
        )
    return {"conversations": convos, "count": len(convos)}


@conversation_router.post("", status_code=201)
async def create_conversation(
    body: CreateConversationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new conversation."""
    conv = await conversation_service.create(
        db, user_id=user.id, title=body.title, mode=body.mode, model=body.model
    )
    return conv


@conversation_router.get("/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a conversation with all its messages."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id and user.role != "admin":
        raise HTTPException(403, "Not your conversation")

    messages = await conversation_service.get_messages(db, conversation_id)
    return {**conv, "messages": messages}


@conversation_router.put("/{conversation_id}")
async def update_conversation(
    conversation_id: str,
    body: UpdateConversationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update conversation title."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id:
        raise HTTPException(403, "Not your conversation")

    updated = await conversation_service.update_title(db, conversation_id, body.title)
    return updated


@conversation_router.delete("/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a conversation and all messages."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id and user.role != "admin":
        raise HTTPException(403, "Not your conversation")

    await conversation_service.delete(db, conversation_id)
    return {"deleted": True}


@conversation_router.post("/{conversation_id}/archive")
async def archive_conversation(
    conversation_id: str,
    body: Optional[ArchiveConversationRequest] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Archive or restore a conversation (owner or admin only)."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id and user.role != "admin":
        raise HTTPException(403, "Not your conversation")

    archived = body.archived if body is not None else True
    ok = await conversation_service.archive(db, conversation_id, archived=archived)
    if not ok:
        raise HTTPException(404, "Conversation not found")
    updated = await conversation_service.get(db, conversation_id)
    return updated


@conversation_router.get("/{conversation_id}/export")
async def export_conversation(
    conversation_id: str,
    fmt: str = Query(default="json", pattern="^(json|markdown)$"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export a conversation transcript as JSON or Markdown (owner or admin only)."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id and user.role != "admin":
        raise HTTPException(403, "Not your conversation")

    messages = await conversation_service.get_messages(db, conversation_id, limit=10_000)
    exported_at = datetime.now(timezone.utc).isoformat()
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", conversation_id) or "conversation"

    if fmt == "json":
        payload = {
            "conversation": conv,
            "messages": messages,
            "exported_at": exported_at,
            "format": "json",
        }
        return JSONResponse(
            content=payload,
            headers={"Content-Disposition": f'attachment; filename="conversation-{safe_id}.json"'},
        )

    lines = [
        f"# {conv['title']}",
        "",
        f"- **Conversation ID:** {conv['id']}",
        f"- **Mode:** {conv['mode']}",
        f"- **Model:** {conv.get('model') or 'default'}",
        f"- **Archived:** {'Yes' if conv.get('is_archived') else 'No'}",
        f"- **Exported:** {exported_at}",
        f"- **Messages:** {len(messages)}",
        "",
        "---",
        "",
    ]
    for msg in messages:
        role_label = (msg.get("role") or "unknown").capitalize()
        ts = msg.get("created_at") or ""
        header = f"### {role_label} ({ts})" if ts else f"### {role_label}"
        lines.append(header)
        lines.append("")
        lines.append(msg.get("content") or "")
        lines.append("")

    markdown_body = "\n".join(lines).rstrip() + "\n"
    return PlainTextResponse(
        content=markdown_body,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="conversation-{safe_id}.md"'},
    )


@conversation_router.post("/{conversation_id}/messages", status_code=201)
async def add_message(
    conversation_id: str,
    body: AddMessageRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add a message to a conversation."""
    conv = await conversation_service.get(db, conversation_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    if conv["user_id"] != user.id:
        raise HTTPException(403, "Not your conversation")

    msg = await conversation_service.add_message(
        db,
        conversation_id=conversation_id,
        role=body.role,
        content=body.content,
        mode=body.mode,
        model=body.model,
        metadata=body.metadata,
    )
    return msg
