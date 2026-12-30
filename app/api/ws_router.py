"""
WebSocket Chat Router — bidirectional real-time communication.

Supports:
    - JWT authentication via ?token=<access_token> query parameter
    - Real-time token streaming (chat, RAG with hybrid search + spotlighting, agent)
    - True mid-generation cancellation (query runs in a background asyncio.Task)
    - Guardrails input/output scanning
    - Live agent step updates & HITL pause/resume
"""

import asyncio
import json
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.auth.security import decode_token, is_token_revoked_persistent
from app.config import get_settings
from app.db.database import async_session
from app.db.models import User
from app.security.guardrails import StreamingPIIRedactor, guardrails
from app.services.llm_service import ollama_service

logger = logging.getLogger(__name__)
settings = get_settings()

ws_router = APIRouter(tags=["WebSocket"])

_active_sessions: dict[str, asyncio.Event] = {}


async def _authenticate_ws(websocket: WebSocket) -> User | None:
    """Verify JWT token supplied via ?token= query parameter."""
    token = websocket.query_params.get("token", "").strip()
    if not token:
        return None
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            return None
        user_id = payload.get("sub")
        if not user_id:
            return None
        async with async_session() as db:
            if await is_token_revoked_persistent(db, token):
                return None
            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            if user is None or not user.is_active:
                return None
            return user
    except Exception:
        return None


class ChatSession:
    """Manages a single authenticated WebSocket chat session."""

    def __init__(self, websocket: WebSocket, session_id: str, user: User):
        self.ws = websocket
        self.session_id = session_id
        self.user = user
        self.cancel_event = asyncio.Event()
        self.current_task: asyncio.Task | None = None
        self.model = settings.OLLAMA_MODEL

    async def send(self, msg: dict):
        try:
            await self.ws.send_json(msg)
        except Exception:
            pass

    def start_task(self, coro):
        """Run query handling concurrently so 'cancel' frames can be received mid-stream."""
        if self.current_task and not self.current_task.done():
            self.cancel_event.set()
            self.current_task.cancel()
        self.cancel_event.clear()
        self.current_task = asyncio.create_task(coro)

    async def handle_query(self, data: dict):
        query = (data.get("query") or "").strip()
        mode = data.get("mode", "chat")
        images = data.get("images") or []
        history = data.get("conversation_history") or []
        file_paths = data.get("file_paths") or []
        self.model = data.get("model") or settings.OLLAMA_MODEL

        if not query:
            await self.send({"type": "error", "message": "Empty query"})
            return

        scan_in = guardrails.scan_input(query)
        if guardrails.should_block(scan_in):
            await self.send({"type": "error", "message": f"Request blocked by AI guardrails: {scan_in.reason}"})
            return

        logger.info(f"[WS:{self.session_id}] Query ({mode}) user={self.user.username}: {query[:80]!r}")

        try:
            if mode == "agent":
                await self._stream_agent(query, file_paths=file_paths, history=history, images=images)
            elif mode == "rag":
                await self._stream_rag(query, history=history)
            else:
                await self._stream_chat(query, history=history, images=images)
        except asyncio.CancelledError:
            await self.send({"type": "done", "answer": "[Generation cancelled]", "cancelled": True})
        except Exception as e:
            logger.error(f"[WS:{self.session_id}] Error: {e}", exc_info=True)
            await self.send({"type": "error", "message": str(e)})

    async def handle_resume(self, _data: dict):
        try:
            await self._stream_agent(query="", resume=True)
        except asyncio.CancelledError:
            await self.send({"type": "done", "answer": "[Generation cancelled]", "cancelled": True})
        except Exception as e:
            logger.error(f"[WS:{self.session_id}] Error: {e}", exc_info=True)
            await self.send({"type": "error", "message": str(e)})

    async def _stream_chat(
        self,
        query: str,
        history: list[dict] | None = None,
        images: list[str] | None = None,
    ):
        """Direct LLM chat with streaming (parses JSON strings from ollama_service)."""
        full_response = ""
        redactor = StreamingPIIRedactor(role=self.user.role)

        async for raw_chunk in ollama_service.generate_stream(
            prompt=query,
            model=self.model,
            conversation_history=history,
            images=images or None,
        ):
            if self.cancel_event.is_set():
                raise asyncio.CancelledError()

            if isinstance(raw_chunk, dict):
                chunk = raw_chunk
            elif isinstance(raw_chunk, str):
                try:
                    chunk = json.loads(raw_chunk)
                except json.JSONDecodeError:
                    if raw_chunk.lstrip().startswith("{"):
                        logger.warning("[WS Chat Stream] Dropping malformed/partial JSON frame")
                        continue
                    full_response += raw_chunk
                    safe_plain = redactor.feed(raw_chunk)
                    if safe_plain:
                        await self.send({"type": "token", "data": safe_plain})
                    continue
                if not isinstance(chunk, dict):
                    continue
            else:
                continue

            if chunk.get("error"):
                redactor.flush()
                await self.send({"type": "error", "message": chunk["error"]})
                return

            token = chunk.get("content", "")
            if token:
                full_response += str(token)
                safe_token = redactor.feed(str(token))
                if safe_token:
                    await self.send({"type": "token", "data": safe_token})

            if chunk.get("done"):
                tail = redactor.flush()
                if tail:
                    await self.send({"type": "token", "data": tail})
                break
        else:
            tail = redactor.flush()
            if tail:
                await self.send({"type": "token", "data": tail})

        scan_out = guardrails.scan_output(full_response, role=self.user.role)
        final_answer = scan_out.sanitized_text if scan_out.sanitized_text is not None else full_response

        await self.send({
            "type": "done",
            "answer": final_answer,
            "model": self.model,
            "metadata": {"mode": "chat", "redacted": not scan_out.is_safe or redactor.redacted},
        })

    async def _stream_rag(self, query: str, history: list[dict] | None = None):
        """RAG query with hybrid search, indirect-injection defense, and spotlighting."""
        from app.services.embedding_service import embedding_service
        from app.services.rag_service import rag_service
        from app.services.vector_service import vector_service

        await self.send({"type": "step", "step": {
            "agent": "rag",
            "action": "searching_documents",
            "result": "Searching indexed documents...",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }})

        query_vector = embedding_service.embed_query(query)
        sparse_query_vector = embedding_service.embed_sparse_query(query)
        results = await vector_service.search(
            query_vector=query_vector,
            sparse_query_vector=sparse_query_vector,
            top_k=settings.RAG_TOP_K,
            user_id=self.user.id,
            user_role=self.user.role,
        )

        if not results:
            await self.send({"type": "done", "answer": "No relevant documents found.", "metadata": {"mode": "rag", "chunks": 0}})
            return

        safe_results, flags = guardrails.sanitize_context_chunks(results)
        if not safe_results:
            await self.send({
                "type": "done",
                "answer": "Retrieved document sections were blocked because they contained suspicious embedded instructions.",
                "metadata": {"mode": "rag", "chunks": 0, "flagged_chunks": len(flags)},
            })
            return

        await self.send({"type": "step", "step": {
            "agent": "rag",
            "action": "found_chunks",
            "result": f"Found {len(safe_results)} safe chunk(s)" + (f" ({len(flags)} flagged)" if flags else ""),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }})

        prompt = rag_service._build_rag_prompt(query, safe_results, history)

        full_response = ""
        redactor = StreamingPIIRedactor(role=self.user.role)
        async for raw_chunk in ollama_service.generate_stream(prompt=prompt, model=self.model):
            if self.cancel_event.is_set():
                raise asyncio.CancelledError()

            if isinstance(raw_chunk, dict):
                chunk = raw_chunk
            elif isinstance(raw_chunk, str):
                try:
                    chunk = json.loads(raw_chunk)
                except json.JSONDecodeError:
                    if raw_chunk.lstrip().startswith("{"):
                        logger.warning("[WS RAG Stream] Dropping malformed/partial JSON frame")
                        continue
                    full_response += raw_chunk
                    safe_plain = redactor.feed(raw_chunk)
                    if safe_plain:
                        await self.send({"type": "token", "data": safe_plain})
                    continue
                if not isinstance(chunk, dict):
                    continue
            else:
                continue

            if chunk.get("error"):
                redactor.flush()
                await self.send({"type": "error", "message": chunk["error"]})
                return

            token = chunk.get("content", "")
            if token:
                full_response += str(token)
                safe_token = redactor.feed(str(token))
                if safe_token:
                    await self.send({"type": "token", "data": safe_token})
            if chunk.get("done"):
                tail = redactor.flush()
                if tail:
                    await self.send({"type": "token", "data": tail})
                break
        else:
            tail = redactor.flush()
            if tail:
                await self.send({"type": "token", "data": tail})

        scan_out = guardrails.scan_output(full_response, role=self.user.role)
        final_answer = scan_out.sanitized_text if scan_out.sanitized_text is not None else full_response

        citations = [
            {"id": i, "filename": r.get("filename", ""), "score": round(r.get("score", 0), 3)}
            for i, r in enumerate(safe_results, 1)
        ]

        await self.send({
            "type": "done",
            "answer": final_answer,
            "model": self.model,
            "metadata": {"mode": "rag", "chunks": len(safe_results), "citations": citations, "redacted": not scan_out.is_safe or redactor.redacted},
        })

    async def _stream_agent(
        self,
        query: str,
        file_paths: list[str] | None = None,
        history: list[dict] | None = None,
        images: list[str] | None = None,
        resume: bool = False,
    ):
        """Agent workflow with live step streaming, path validation, and HITL pause/resume."""
        from app.agents.graph import agent_graph, stream_agent_workflow
        from app.agents.tools import _resolve_allowed_path

        if agent_graph is None:
            await self.send({"type": "error", "message": "Agent graph not compiled"})
            return

        safe_paths: list[str] = []
        for fp in (file_paths or []):
            try:
                safe_paths.append(str(_resolve_allowed_path(
                    fp,
                    workspace_dir=settings.WORKSPACE_DIR,
                    user_id=self.user.id,
                    user_role=self.user.role,
                )))
            except ValueError as exc:
                await self.send({"type": "error", "message": str(exc)})
                return

        async for update in stream_agent_workflow(
            query,
            file_paths=safe_paths,
            history=history,
            thread_id=self.session_id,
            resume=resume,
            images=images,
            metadata={"user_role": self.user.role, "user_id": self.user.id},
        ):
            if self.cancel_event.is_set():
                raise asyncio.CancelledError()

            if update["type"] == "step":
                await self.send({"type": "step", "step": update["step"]})
            elif update["type"] == "paused":
                await self.send({
                    "type": "paused",
                    "pending_node": update.get("pending_node"),
                    "message": update.get("message"),
                })
            elif update["type"] == "answer":
                scan_out = guardrails.scan_output(update["answer"], role=self.user.role)
                final_answer = scan_out.sanitized_text if scan_out.sanitized_text is not None else update["answer"]
                await self.send({
                    "type": "done",
                    "answer": final_answer,
                    "model": self.model,
                    "metadata": {
                        "mode": "agent",
                        "intent": update.get("intent"),
                        "active_agent": update.get("active_agent"),
                    },
                })
            elif update["type"] == "error":
                await self.send({"type": "error", "message": update.get("error", "Unknown agent error")})


@ws_router.websocket("/ws/chat/{session_id}")
async def websocket_chat(websocket: WebSocket, session_id: str):
    """Authenticated WebSocket endpoint for real-time chat, RAG, and agents."""
    user = await _authenticate_ws(websocket)
    if user is None:
        await websocket.close(code=1008, reason="Authentication required")
        return

    await websocket.accept()
    scoped_key = f"{user.id}::{session_id}"
    session = ChatSession(websocket, session_id, user=user)
    _active_sessions[scoped_key] = session.cancel_event

    logger.info(f"[WS] Client connected: {scoped_key} (user={user.username})")

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                await session.send({"type": "error", "message": "Invalid JSON"})
                continue

            msg_type = data.get("type", "")

            if msg_type == "query":
                session.start_task(session.handle_query(data))
            elif msg_type == "resume":
                session.start_task(session.handle_resume(data))
            elif msg_type == "cancel":
                session.cancel_event.set()
                if session.current_task and not session.current_task.done():
                    session.current_task.cancel()
                logger.info(f"[WS:{scoped_key}] Cancel requested")
            elif msg_type == "ping":
                await session.send({"type": "pong"})
            else:
                await session.send({"type": "error", "message": f"Unknown type: {msg_type}"})

    except WebSocketDisconnect:
        logger.info(f"[WS] Client disconnected: {scoped_key}")
    except Exception as e:
        logger.error(f"[WS:{scoped_key}] Error: {e}", exc_info=True)
    finally:
        if session.current_task and not session.current_task.done():
            session.current_task.cancel()
        _active_sessions.pop(scoped_key, None)
