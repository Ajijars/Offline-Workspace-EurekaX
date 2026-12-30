"""
API Routes – all HTTP endpoints for the Local LLM Assistant.

Endpoints:
    POST /api/chat              – Generate a complete response
    POST /api/chat/stream       – Stream response via SSE
    GET  /api/health            – Health check (API + Ollama + Qdrant)
    GET  /api/models            – List available Ollama models

    POST   /api/rag/upload      – Upload & index a document
    POST   /api/rag/query       – RAG query (non-streaming)
    POST   /api/rag/query/stream – RAG query (SSE streaming)
    GET    /api/rag/documents   – List indexed documents
    DELETE /api/rag/documents/{doc_id} – Delete a document
    GET    /api/rag/stats       – Vector store statistics
"""

import logging
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user, require_admin
from app.db.database import get_db
from app.db.models import User
from app.security.anomaly_detector import anomaly_detector
from app.security.guardrails import guardrails

from app.api.schemas import (
    ChatRequest,
    ChatResponse,
    ModelInfo,
    ModelsResponse,
    DocumentUploadResponse,
    RAGQueryRequest,
    RAGQueryResponse,
    DocumentCompareRequest,
    SourceChunk,
    DocumentInfo,
    DocumentListResponse,
    RAGStatsResponse,
    # Step 3 – Agent schemas
    AgentRequest,
    AgentResponse,
    AgentStep,
    AgentStatusResponse,
    AgentFileUploadResponse,
)
from app.config import get_settings
from app.services.llm_service import ollama_service

logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# LLM Router (Step 1)
# ──────────────────────────────────────────────

router = APIRouter(prefix="/api", tags=["LLM"])


_ALLOWED_AGENT_EXTENSIONS = {
    ".csv", ".json", ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tiff", ".tif", ".gif", ".txt", ".pdf",
}


def _validate_agent_file_paths(
    file_paths: list[str],
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> list[str]:
    """Ensure client-supplied agent file paths stay strictly inside the caller's authorized root."""
    from app.agents.tools import _resolve_allowed_path

    settings = get_settings()
    validated: list[str] = []
    for fp in file_paths:
        try:
            resolved = _resolve_allowed_path(
                fp,
                workspace_dir=settings.WORKSPACE_DIR,
                user_id=user_id,
                user_role=user_role,
            )
            validated.append(str(resolved))
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
    return validated


@router.post("/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Send a message to the local LLM and receive a complete response.

    Applies prompt-injection input scanning and role-aware PII output scanning.
    """
    try:
        scan_in = guardrails.scan_input(request.message)
        if guardrails.should_block(scan_in):
            await anomaly_detector.create_alert(
                db, user_id=user.id, alert_type="prompt_injection", severity="high",
                message=f"Blocked chat prompt injection: {scan_in.reason}",
            )
            raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")

        from app.services.aegis_bridge import aegis_bridge
        if aegis_bridge.enabled:
            aegis_in = aegis_bridge.inspect_input(
                request.message, session_id=f"chat:{user.id}", user_id=user.id, user_role=user.role,
            )
            if aegis_in.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")
            parent_envs = [aegis_in["envelope"]["envelope_id"]] if aegis_in.get("envelope") else []
        else:
            parent_envs = []

        history = [msg.model_dump() for msg in request.conversation_history]

        result = await ollama_service.generate(
            prompt=request.message,
            model=request.model,
            conversation_history=history,
            temperature=request.temperature,
            images=request.images or None,
        )

        scan_out = guardrails.scan_output(result["response"], role=user.role)
        response_text = scan_out.sanitized_text if scan_out.sanitized_text is not None else result["response"]
        if aegis_bridge.enabled:
            aegis_out = aegis_bridge.inspect_output(
                response_text, session_id=f"chat:{user.id}", user_id=user.id, user_role=user.role,
                parent_envelopes=parent_envs,
            )
            if aegis_out.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_out.get("reason") or "Output blocked by AEGIS")
            if aegis_out.get("sanitized_text") is not None:
                response_text = aegis_out["sanitized_text"]

        return ChatResponse(
            response=response_text,
            model=result["model"],
            created_at=datetime.now(),
            total_duration_ms=result.get("total_duration_ms"),
            tokens_per_second=result.get("tokens_per_second"),
        )

    except HTTPException:
        raise
    except ConnectionError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    last_event_id: str = Header(None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Stream a response from the local LLM using Server-Sent Events (SSE).
    """
    scan_in = guardrails.scan_input(request.message)
    if guardrails.should_block(scan_in):
        await anomaly_detector.create_alert(
            db, user_id=user.id, alert_type="prompt_injection", severity="high",
            message=f"Blocked streaming chat prompt injection: {scan_in.reason}",
        )
        raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")

    from app.services.aegis_bridge import aegis_bridge
    if aegis_bridge.enabled:
        aegis_in = aegis_bridge.inspect_input(
            request.message, session_id=f"chat:{user.id}", user_id=user.id, user_role=user.role,
        )
        if aegis_in.get("decision") == "BLOCK":
            raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")

    history = [msg.model_dump() for msg in request.conversation_history]

    if last_event_id:
        logger.info(f"Resuming chat stream from event ID: {last_event_id}")

    async def event_generator():
        import json as _json
        from app.security.guardrails import StreamingPIIRedactor

        redactor = StreamingPIIRedactor(role=user.role)
        done_seen = False
        async for raw_chunk in ollama_service.generate_stream(
            prompt=request.message,
            model=request.model,
            conversation_history=history,
            temperature=request.temperature,
            images=request.images or None,
        ):
            if isinstance(raw_chunk, dict):
                parsed = dict(raw_chunk)
            elif isinstance(raw_chunk, str):
                try:
                    parsed = _json.loads(raw_chunk)
                except _json.JSONDecodeError:
                    if raw_chunk.lstrip().startswith("{"):
                        logger.warning("[Chat Stream] Dropping malformed/partial JSON frame to prevent unvalidated leakage")
                        continue
                    safe_plain = redactor.feed(raw_chunk)
                    if safe_plain:
                        yield {"data": _json.dumps({"content": safe_plain, "done": False})}
                    continue
                if not isinstance(parsed, dict):
                    continue
            else:
                continue
            if parsed.get("error"):
                redactor.flush()
                yield {"data": _json.dumps(parsed)}
                return
            tok = parsed.get("content", "")
            done = bool(parsed.get("done"))
            safe_tok = redactor.feed(str(tok)) if tok else ""
            if done:
                safe_tok += redactor.flush()
                done_seen = True
            parsed["content"] = safe_tok
            if redactor.redacted and done:
                parsed["redacted"] = True
            yield {"data": _json.dumps(parsed)}
        if not done_seen:
            tail = redactor.flush()
            yield {"data": _json.dumps({
                "content": tail,
                "done": True,
                "interrupted": True,
                **({"redacted": True} if redactor.redacted else {}),
            })}

    return EventSourceResponse(
        event_generator(),
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/health")
async def health_check():
    """
    Comprehensive health check — API, Ollama, Qdrant, SQLite, LangGraph, disk, memory.

    Returns detailed status and diagnostics for all services.
    """
    import os
    import shutil
    import time

    settings = get_settings()
    services = {}

    # 1. Ollama
    t0 = time.monotonic()
    ollama_healthy = await ollama_service.check_health()
    ollama_latency = round((time.monotonic() - t0) * 1000)
    services["ollama"] = {
        "status": "healthy" if ollama_healthy else "unreachable",
        "url": settings.OLLAMA_BASE_URL,
        "model": settings.OLLAMA_MODEL,
        "latency_ms": ollama_latency,
    }

    # 2. Qdrant
    try:
        from app.services.vector_service import vector_service
        t0 = time.monotonic()
        qdrant_healthy = await vector_service.check_health()
        qdrant_latency = round((time.monotonic() - t0) * 1000)
        qdrant_info = {"status": "healthy" if qdrant_healthy else "unreachable", "latency_ms": qdrant_latency}
        if qdrant_healthy:
            try:
                stats = await vector_service.get_collection_stats()
                qdrant_info["vectors"] = stats.get("vectors_count", 0)
                qdrant_info["collection"] = settings.QDRANT_COLLECTION_NAME
            except Exception:
                pass
        services["qdrant"] = qdrant_info
    except Exception:
        services["qdrant"] = {"status": "unreachable"}

    # 3. LangGraph
    try:
        from app.agents.graph import agent_graph
        services["langgraph"] = {"status": "healthy" if agent_graph is not None else "unavailable"}
    except Exception:
        services["langgraph"] = {"status": "unavailable"}

    # 4. SQLite
    try:
        db_path = os.path.join("data", "eurekax.db")
        if os.path.exists(db_path):
            db_size = os.path.getsize(db_path)
            services["sqlite"] = {
                "status": "healthy",
                "path": db_path,
                "size_mb": round(db_size / (1024 * 1024), 2),
            }
        else:
            services["sqlite"] = {"status": "no_database"}
    except Exception as e:
        services["sqlite"] = {"status": "error", "error": str(e)}

    # 4b. Scheduler status (truthfully reports whether APScheduler is installed and running)
    try:
        from app.services.scheduler_service import scheduler_service
        services["scheduler"] = scheduler_service.status()
    except Exception as e:
        services["scheduler"] = {"apscheduler_installed": False, "running": False, "operational": False, "error": str(e)}

    # 5. System resources
    try:
        disk = shutil.disk_usage(".")
        system = {
            "disk_free_gb": round(disk.free / (1024**3), 1),
            "disk_total_gb": round(disk.total / (1024**3), 1),
            "disk_used_percent": round((disk.used / disk.total) * 100, 1),
        }
        # Upload directory size
        upload_dir = settings.UPLOAD_DIR
        if os.path.exists(upload_dir):
            upload_size = sum(
                f.stat().st_size for f in Path(upload_dir).rglob("*") if f.is_file()
            )
            system["uploads_mb"] = round(upload_size / (1024 * 1024), 2)
            system["uploads_count"] = sum(1 for _ in Path(upload_dir).rglob("*") if _.is_file())
        services["system"] = system
    except Exception:
        services["system"] = {}

    # Overall status
    all_healthy = (
        services.get("ollama", {}).get("status") == "healthy"
        and services.get("qdrant", {}).get("status") == "healthy"
    )

    return {
        "status": "healthy" if all_healthy else "degraded",
        "version": settings.APP_VERSION,
        "services": services,
        "timestamp": datetime.now().isoformat(),
    }


@router.get("/models", response_model=ModelsResponse)
async def list_models(user: User = Depends(get_current_user)):
    """
    List all models available in the local Ollama instance.
    
    Returns model names, sizes, and the currently configured default.
    """
    settings = get_settings()

    try:
        models_data = await ollama_service.list_models()
        models = [ModelInfo(**m) for m in models_data]
    except Exception as e:
        logger.error(f"Failed to list models: {e}")
        models = []

    return ModelsResponse(
        models=models,
        default_model=settings.OLLAMA_MODEL,
    )


# ──────────────────────────────────────────────
# RAG Router (Step 2)
# ──────────────────────────────────────────────

rag_router = APIRouter(prefix="/api/rag", tags=["RAG"])


@rag_router.post("/upload", response_model=DocumentUploadResponse)
async def upload_document(
    file: UploadFile = File(...),
    visibility: str = Form(default="private"),
    x_checksum_sha256: str = Header(None, description="Optional SHA-256 checksum for integrity verification"),
    user: User = Depends(get_current_user),
):
    """
    Upload a document and index it in the RAG pipeline with ACL metadata.

    Supports: PDF, DOCX, PPTX, TXT, CSV, MD, HTML, HTM, JSON.
    Employees default to 'private'; only admins may publish org-wide 'shared' documents.
    """
    from app.services.document_service import ChecksumMismatchError, FileTooLargeError
    from app.services.rag_service import rag_service

    if visibility not in ("private", "shared", "role"):
        raise HTTPException(status_code=400, detail="visibility must be 'private', 'shared', or 'role'")
    if visibility != "private" and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only administrators can publish shared or role-wide documents")

    try:
        allowed_roles = ["admin", "employee"] if visibility == "shared" else ["admin"]
        result = await rag_service.ingest_document(
            file,
            owner_id=user.id,
            visibility=visibility,
            allowed_roles=allowed_roles,
            expected_sha256=x_checksum_sha256,
        )
        return DocumentUploadResponse(**result)

    except HTTPException:
        raise
    except FileTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))
    except ChecksumMismatchError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Upload failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Upload failed: {str(e)}")
    finally:
        await file.close()


@rag_router.post("/query", response_model=RAGQueryResponse)
async def rag_query(
    request: RAGQueryRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Ask a question and get a RAG-augmented answer.
    """
    from app.services.rag_service import rag_service

    try:
        scan_in = guardrails.scan_input(request.question)
        if guardrails.should_block(scan_in):
            await anomaly_detector.create_alert(
                db, user_id=user.id, alert_type="prompt_injection", severity="high",
                message=f"Blocked RAG prompt injection: {scan_in.reason}",
            )
            raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")

        from app.services.aegis_bridge import aegis_bridge
        if aegis_bridge.enabled:
            aegis_in = aegis_bridge.inspect_input(
                request.question, session_id=f"rag:{user.id}", user_id=user.id, user_role=user.role,
            )
            if aegis_in.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")
            parent_envs = [aegis_in["envelope"]["envelope_id"]] if aegis_in.get("envelope") else []
        else:
            parent_envs = []

        history = [msg.model_dump() for msg in request.conversation_history]
        result = await rag_service.query(
            question=request.question,
            top_k=request.top_k,
            model=request.model,
            temperature=request.temperature,
            conversation_history=history,
            user_id=user.id,
            user_role=user.role,
        )

        scan_out = guardrails.scan_output(result["answer"], role=user.role)
        answer_text = scan_out.sanitized_text if scan_out.sanitized_text is not None else result["answer"]
        if aegis_bridge.enabled:
            aegis_out = aegis_bridge.inspect_output(
                answer_text, session_id=f"rag:{user.id}", user_id=user.id, user_role=user.role,
                parent_envelopes=parent_envs,
            )
            if aegis_out.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_out.get("reason") or "Output blocked by AEGIS")
            if aegis_out.get("sanitized_text") is not None:
                answer_text = aegis_out["sanitized_text"]
        sources = [SourceChunk(**s) for s in result.get("sources", [])]

        return RAGQueryResponse(
            answer=answer_text,
            sources=sources,
            model=result["model"],
            total_duration_ms=result["total_duration_ms"],
            tokens_per_second=result.get("tokens_per_second"),
        )

    except HTTPException:
        raise
    except ConnectionError as e:
        raise HTTPException(status_code=503, detail=str(e))
    except Exception as e:
        logger.error(f"RAG query failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@rag_router.post("/query/stream")
async def rag_query_stream(
    request: RAGQueryRequest,
    last_event_id: str = Header(None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Stream a RAG-augmented answer via Server-Sent Events.
    """
    from app.services.rag_service import rag_service

    scan_in = guardrails.scan_input(request.question)
    if guardrails.should_block(scan_in):
        await anomaly_detector.create_alert(
            db, user_id=user.id, alert_type="prompt_injection", severity="high",
            message=f"Blocked streaming RAG prompt injection: {scan_in.reason}",
        )
        raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")

    from app.services.aegis_bridge import aegis_bridge
    if aegis_bridge.enabled:
        aegis_in = aegis_bridge.inspect_input(
            request.question, session_id=f"rag:{user.id}", user_id=user.id, user_role=user.role,
        )
        if aegis_in.get("decision") == "BLOCK":
            raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")

    history = [msg.model_dump() for msg in request.conversation_history]
    if last_event_id:
        logger.info(f"Resuming RAG stream from event ID: {last_event_id}")

    async def event_generator():
        async for chunk in rag_service.query_stream(
            question=request.question,
            top_k=request.top_k,
            model=request.model,
            temperature=request.temperature,
            conversation_history=history,
            user_id=user.id,
            user_role=user.role,
        ):
            yield {"data": chunk}

    return EventSourceResponse(
        event_generator(),
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        }
    )


@rag_router.post("/compare")
async def compare_documents(
    request: DocumentCompareRequest,
    user: User = Depends(get_current_user),
):
    """Compare two indexed documents (ACL-enforced for both)."""
    from app.services.rag_service import rag_service

    try:
        if request.custom_prompt:
            scan_in = guardrails.scan_input(request.custom_prompt)
            if guardrails.should_block(scan_in):
                raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")

        answer = await rag_service.compare_documents(
            doc1_id=request.doc1_id,
            doc2_id=request.doc2_id,
            custom_prompt=request.custom_prompt,
            user_id=user.id,
            user_role=user.role,
        )
        scan_out = guardrails.scan_output(answer, role=user.role)
        return {"answer": scan_out.sanitized_text if scan_out.sanitized_text is not None else answer}
    except HTTPException:
        raise
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        logger.error(f"Document comparison failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@rag_router.get("/documents", response_model=DocumentListResponse)
async def list_documents(user: User = Depends(get_current_user)):
    """List documents accessible to the authenticated user."""
    from app.services.rag_service import rag_service

    try:
        docs = await rag_service.list_documents(user_id=user.id, user_role=user.role)
        doc_infos = [DocumentInfo(**d) for d in docs]
        return DocumentListResponse(
            documents=doc_infos,
            total_count=len(doc_infos),
        )
    except Exception as e:
        logger.error(f"Failed to list documents: {e}")
        return DocumentListResponse(documents=[], total_count=0)


@rag_router.get("/documents/{doc_id}/download")
async def download_document(doc_id: str, user: User = Depends(get_current_user)):
    """
    Download an accessible document (ACL-enforced).
    Supports HTTP Range requests automatically via FileResponse.
    """
    from app.services.rag_service import rag_service

    docs = await rag_service.list_documents(user_id=user.id, user_role=user.role)
    doc = next((d for d in docs if d["doc_id"] == doc_id), None)

    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")

    raw_path = doc.get("file_path")
    if not raw_path:
        raise HTTPException(status_code=404, detail="File content not found on disk")

    upload_root = Path(get_settings().UPLOAD_DIR).resolve()
    resolved = Path(raw_path).resolve()
    try:
        resolved.relative_to(upload_root)
    except ValueError:
        raise HTTPException(status_code=403, detail="Access denied")

    if not resolved.exists() or not resolved.is_file():
        raise HTTPException(status_code=404, detail="File content not found on disk")

    return FileResponse(str(resolved), filename=Path(doc["filename"]).name, headers={"Accept-Ranges": "bytes"})


@rag_router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str, user: User = Depends(get_current_user)):
    """Delete a document (owner or admin only)."""
    from app.services.rag_service import rag_service

    try:
        deleted = await rag_service.delete_document(doc_id, user_id=user.id, user_role=user.role)
        if deleted:
            return {"status": "deleted", "doc_id": doc_id}
        else:
            raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")
    except PermissionError as e:
        raise HTTPException(status_code=403, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Failed to delete document: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class UpdateDocumentACLRequest(BaseModel):
    visibility: str = Field(..., pattern="^(private|shared|role)$")
    allowed_roles: list[str] | None = None


class BackfillACLRequest(BaseModel):
    owner_id: str = Field(..., min_length=1)
    visibility: str = Field(default="private", pattern="^(private|shared|role)$")
    allowed_roles: list[str] | None = None


@rag_router.put("/documents/{doc_id}/acl")
async def update_document_acl(
    doc_id: str,
    body: UpdateDocumentACLRequest,
    user: User = Depends(get_current_user),
):
    """Update visibility/role permissions on an indexed document (owner or admin; sharing requires admin)."""
    from app.services.vector_service import vector_service

    meta = await vector_service.get_document_metadata(doc_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Document {doc_id} not found")
    if user.role != "admin" and meta.get("owner_id") != user.id:
        raise HTTPException(status_code=403, detail="Only the document owner or an admin can update ACLs")
    if body.visibility != "private" and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only administrators can publish shared or role-wide documents")

    updated = await vector_service.update_document_acl(
        doc_id, visibility=body.visibility, allowed_roles=body.allowed_roles
    )
    return {"doc_id": doc_id, "updated_chunks": updated, "visibility": body.visibility}


@rag_router.post("/admin/backfill-acl")
async def backfill_legacy_acl(
    body: BackfillACLRequest,
    admin: User = Depends(require_admin),
):
    """Assign ACL metadata to legacy Qdrant chunks missing owner_id without re-embedding (admin only)."""
    from app.services.vector_service import vector_service

    updated = await vector_service.backfill_legacy_acl(
        owner_id=body.owner_id,
        visibility=body.visibility,
        allowed_roles=body.allowed_roles,
    )
    return {"updated_chunks": updated, "owner_id": body.owner_id, "visibility": body.visibility}


@rag_router.get("/stats", response_model=RAGStatsResponse)
async def rag_stats(user: User = Depends(get_current_user)):
    """Get RAG pipeline statistics scoped to documents accessible to the caller."""
    from app.services.rag_service import rag_service

    try:
        stats = await rag_service.get_stats(user_id=user.id, user_role=user.role)
        return RAGStatsResponse(**stats)
    except Exception as e:
        logger.error(f"Failed to get RAG stats: {e}")
        return RAGStatsResponse()


# ──────────────────────────────────────────────
# Agent Router (Step 3 – LangGraph)
# ──────────────────────────────────────────────

agent_router = APIRouter(prefix="/api/agent", tags=["Agent"])


@agent_router.post("/upload", response_model=AgentFileUploadResponse)
async def upload_agent_file(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """
    Save a file for the Data / File / Vision agents.
    Validates file extension and enforces MAX_FILE_SIZE_MB limit.
    """
    import os
    import uuid
    from app.services.document_service import (
        FileTooLargeError,
        _sanitize_upload_filename,
        stream_upload_to_file,
    )

    from app.agents.tools import _user_workspace_root

    settings = get_settings()
    user_ws = _user_workspace_root(settings.WORKSPACE_DIR, user_id=user.id, user_role=user.role)
    dest_dir = (user_ws / "agent_files").resolve()
    dest_dir.relative_to(user_ws)
    dest_dir.mkdir(parents=True, exist_ok=True)

    try:
        safe_name = _sanitize_upload_filename(file.filename)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    ext = Path(safe_name).suffix.lower()
    if ext not in _ALLOWED_AGENT_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {', '.join(sorted(_ALLOWED_AGENT_EXTENSIONS))}",
        )

    max_bytes = settings.MAX_FILE_SIZE_MB * 1024 * 1024
    file_prefix = uuid.uuid4().hex[:8]
    tmp_path: Path | None = None
    try:
        tmp_path, file_size, _sha256 = await stream_upload_to_file(
            file,
            dest_dir,
            max_bytes=max_bytes,
            prefix=f".{file_prefix}_",
            suffix=".part",
        )
        dest = (dest_dir / f"{file_prefix}_{safe_name}").resolve()
        dest.relative_to(dest_dir)
        os.replace(tmp_path, dest)
        tmp_path = None
    except FileTooLargeError as e:
        raise HTTPException(status_code=413, detail=str(e))
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        await file.close()

    logger.info("[Agent Upload] Saved %s (%s bytes) by %s", dest, file_size, user.username)
    return AgentFileUploadResponse(
        filename=safe_name,
        path=str(dest),
        size_bytes=file_size,
        status="saved",
    )


@agent_router.post("/run", response_model=AgentResponse)
async def run_agent(
    request: AgentRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Run the multi-agent LangGraph workflow for a user query."""
    from app.agents.graph import run_agent_workflow

    from app.services.aegis_bridge import aegis_bridge
    parent_envs: list[str] = []
    if not request.resume:
        scan_in = guardrails.scan_input(request.query)
        if guardrails.should_block(scan_in):
            await anomaly_detector.create_alert(
                db, user_id=user.id, alert_type="prompt_injection", severity="high",
                message=f"Blocked agent prompt injection: {scan_in.reason}",
            )
            raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")
        if aegis_bridge.enabled:
            aegis_in = aegis_bridge.inspect_input(
                request.query, session_id=f"agent:{request.thread_id}", user_id=user.id, user_role=user.role,
            )
            if aegis_in.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")
            if aegis_in.get("envelope"):
                parent_envs = [aegis_in["envelope"]["envelope_id"]]

    safe_paths = _validate_agent_file_paths(request.file_paths, user_id=user.id, user_role=user.role)
    history = [msg.model_dump() for msg in request.conversation_history]

    try:
        result = await run_agent_workflow(
            query=request.query,
            file_paths=safe_paths,
            images=request.images,
            history=history,
            thread_id=request.thread_id,
            resume=request.resume,
            metadata={"user_role": user.role, "user_id": user.id},
        )

        scan_out = guardrails.scan_output(result["answer"], role=user.role)
        answer_text = scan_out.sanitized_text if scan_out.sanitized_text is not None else result["answer"]
        if aegis_bridge.enabled:
            aegis_out = aegis_bridge.inspect_output(
                answer_text, session_id=f"agent:{request.thread_id}", user_id=user.id, user_role=user.role,
                parent_envelopes=parent_envs,
            )
            if aegis_out.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_out.get("reason") or "Output blocked by AEGIS")
            if aegis_out.get("sanitized_text") is not None:
                answer_text = aegis_out["sanitized_text"]
        steps = [AgentStep(**s) for s in result.get("agent_steps", [])]

        meta_out = dict(result.get("metadata") or {})
        if result.get("paused"):
            meta_out["paused"] = True
            meta_out["pending_node"] = result.get("pending_node")

        return AgentResponse(
            answer=answer_text,
            intent=result["intent"],
            active_agent=result["active_agent"],
            agent_steps=steps,
            error=result.get("error"),
            metadata=meta_out,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Agent workflow failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@agent_router.post("/run/stream")
async def run_agent_stream(
    request: AgentRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Stream the multi-agent workflow response via Server-Sent Events."""
    from app.agents.graph import stream_agent_workflow

    from app.services.aegis_bridge import aegis_bridge
    parent_envs: list[str] = []
    if not request.resume:
        scan_in = guardrails.scan_input(request.query)
        if guardrails.should_block(scan_in):
            await anomaly_detector.create_alert(
                db, user_id=user.id, alert_type="prompt_injection", severity="high",
                message=f"Blocked streaming agent prompt injection: {scan_in.reason}",
            )
            raise HTTPException(status_code=400, detail=f"Request blocked by AI guardrails: {scan_in.reason}")
        if aegis_bridge.enabled:
            aegis_in = aegis_bridge.inspect_input(
                request.query, session_id=f"agent:{request.thread_id}", user_id=user.id, user_role=user.role,
            )
            if aegis_in.get("decision") == "BLOCK":
                raise HTTPException(status_code=403, detail=aegis_in.get("reason") or "Blocked by AEGIS")
            if aegis_in.get("envelope"):
                parent_envs = [aegis_in["envelope"]["envelope_id"]]

    safe_paths = _validate_agent_file_paths(request.file_paths, user_id=user.id, user_role=user.role)
    history = [msg.model_dump() for msg in request.conversation_history]

    async def event_generator():
        import json as _json
        async for event in stream_agent_workflow(
            query=request.query,
            file_paths=safe_paths,
            images=request.images,
            history=history,
            thread_id=request.thread_id,
            resume=request.resume,
            metadata={"user_role": user.role, "user_id": user.id},
        ):
            if event.get("type") == "answer" and event.get("answer"):
                scan_out = guardrails.scan_output(event["answer"], role=user.role)
                if scan_out.sanitized_text is not None:
                    event["answer"] = scan_out.sanitized_text
                if aegis_bridge.enabled:
                    aegis_out = aegis_bridge.inspect_output(
                        event["answer"], session_id=f"agent:{request.thread_id}",
                        user_id=user.id, user_role=user.role, parent_envelopes=parent_envs,
                    )
                    if aegis_out.get("decision") == "BLOCK":
                        event = {"type": "error", "error": aegis_out.get("reason") or "Output blocked by AEGIS", "done": True}
                    elif aegis_out.get("sanitized_text") is not None:
                        event["answer"] = aegis_out["sanitized_text"]
            yield {"data": _json.dumps(event)}

    return EventSourceResponse(
        event_generator(),
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        }
    )


@agent_router.get("/status", response_model=AgentStatusResponse)
async def agent_status(user: User = Depends(get_current_user)):
    """
    Check the health and configuration of the multi-agent system.

    Returns whether the LangGraph is compiled and lists available agents.
    """
    from app.agents.graph import agent_graph

    is_compiled = agent_graph is not None

    return AgentStatusResponse(
        status="ready" if is_compiled else "unavailable",
        graph_compiled=is_compiled,
        available_agents=[
            "rag_agent",
            "data_agent",
            "file_agent",
            "code_agent",
            "vision_agent",
            "general_agent",
        ],
        intent_classes=["rag", "data", "file", "code", "vision", "general"],
    )


@agent_router.get("/tools")
async def list_agent_tools(user: User = Depends(get_current_user)):
    """List declared agent tools and their safety/permission metadata."""
    from app.agents.tool_registry import list_tools

    tools = list_tools()
    return {"tools": tools, "count": len(tools)}
