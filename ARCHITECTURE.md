# EurekaX — Architecture Overview

**Project Root:** `C:\EurekaX_Offline_Workspace\EurekaX`  
**Version:** `4.0.0` (Offline-First Enterprise AI Platform)

## 1. High-Level System Architecture

```mermaid
flowchart LR
    U["Browser (Next.js 16 App Router, 127.0.0.1:3000)"] -->|"/api/* rewrite or direct SSE"| API["FastAPI Backend (127.0.0.1:8000, app/main.py)"]
    U <-->|"WS /ws/chat/{id}?token=JWT"| WS["ws_router.py (asyncio.Task cancel)"]
    API --> MW["CORS -> RequestSizeLimit (fast-401/413) -> StreamingAwareGZip -> Idempotency -> SecurityHeaders -> RequestID -> SlowAPI"]
    MW --> RT["Routers: auth, routes(llm/rag/agent), conversations, governance, security, query, database, workspace, pipelines, jobs, okf"]
    RT --> SEC["app/security/: guardrails (NFKC+Luhn+Spotlight), query_sanitizer, anomaly_detector"]
    RT --> DOC["document_service (1 MiB stream, PDF/OCR/DOCX/PPTX/TXT/MD/CSV/JSON/HTML)"]
    DOC --> RAG["rag_service (dedup SHA-256 + chunk + BGE + BM25)"]
    RAG --> QD["Qdrant Local (sih_documents, 384d + sparse, ACL filter)"]
    RT --> LG["LangGraph Multi-Agent (graph.py + 6 agents + tool_registry.py)"]
    LG --> TOOLS["tools.py (Docker sandbox w/ python -I fallback)"]
    RT --> DB["SQLite (data/eurekax.db: 18 tables)"]
    RT --> NB["Notebook JSON + .versions/ (workspace/notebooks/)"]
    RT --> OLL["Ollama Local (127.0.0.1:11434: qwen3:8b, coder:7b, vl:7b)"]
```

## 2. Backend Module Layout (`app/`)

- **`app/config.py`:** Typed `pydantic-settings` configuration (`APP_HOST=127.0.0.1`, `QDRANT_COLLECTION_NAME=sih_documents`, `MAX_FILE_SIZE_MB=50`, ephemeral CSPRNG `JWT_SECRET_KEY` fallback).
- **`app/main.py`:** Lifespan management (DB init, Ollama warm-up, Qdrant init, background embedding warm-up, LangGraph compile, optional APScheduler start/reload) + middleware stack including `RequestSizeLimitMiddleware` (fast-`401` on unauth uploads, `Content-Length` + chunked stream `413` caps, single `http.response.start`).
- **`app/auth/`:** `bcrypt` hashing, `HS256` JWT access/refresh tokens, SHA-256 persistent `RevokedToken` table, `PUT /users/{id}/status`, `POST /change-password`, `POST /logout`, `require_admin`.
- **`app/services/`:** `document_service`, `embedding_service`, `vector_service` (fail-closed ACL + SHA-256 dedup), `rag_service`, `llm_service`, `conversation_service` (search/archive/export), `notebook_service` (version restore), `pipeline_service`, `scheduler_service` (fail-closed creator-role SQL validation), `sql_service`, `mongodb_service`, `databricks_service`, `catalog_service`, `okf_service`, `audit_service`, `watchdog_service`.
- **`app/agents/`:** `graph.py`, `supervisor.py`, `planner.py`, `rag_agent.py`, `data_agent.py`, `file_agent.py`, `code_agent.py`, `vision_agent.py`, `general_agent.py`, `tools.py`, `catalog_tool.py`, `tool_registry.py` (`GET /api/agent/tools`).
- **`app/security/`:** `guardrails.py` (NFKC, zero-width stripping, HTML comment inspection, nonce spotlighting, Luhn CC + role-aware PII redaction), `query_sanitizer.py`, `anomaly_detector.py`.

## 3. Frontend Architecture (`frontend/src/`)

- **Framework:** Next.js `16.3.4` (App Router, Turbopack, `output: 'standalone'`), React `19.2.8`, TypeScript `5`, Zustand `5.0.15`.
- **Routes (20 static pages):** `/`, `/login`, `/chat`, `/history`, `/dashboard`, `/admin-home`, `/employee-home`, `/admin`, `/governance`, `/security`, `/audit`, `/monitoring`, `/databases`, `/sql-editor`, `/workspace`, `/pipelines`, `/jobs`, `/okf`, `/_not-found`.
- **API Client:** `authFetch` with automatic JWT refresh rotation, `resilientFetch`, `pushToast` singleton-safe toast dispatch, zero external font CDNs.

## 4. Independence & Future AEGIS Integration Boundary

EurekaX has zero imports from `C:\AEGIS`, its own `venv/`, SQLite DB (`data/eurekax.db`), and Qdrant store (`qdrant_data/`). Future security control-plane integration happens strictly via HTTP (`sdk/aegis_client`, `X-AEGIS-Key`, fail-closed) at input, RAG context, memory, tool execution, agent handoff, and output boundaries.
