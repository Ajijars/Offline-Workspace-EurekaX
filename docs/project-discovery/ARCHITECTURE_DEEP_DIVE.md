# EurekaX — Architecture Deep Dive & Execution Flows

**Audit Date:** 2026-12-21  
**Verified Against:** `app/main.py`, `app/agents/graph.py`, `app/services/*`, `frontend/next.config.ts`, `frontend/src/lib/*`.

---

## 1. High-Level System Architecture

```mermaid
flowchart TB
    User["Browser (:3000)"] --> Next["Next.js 16 Standalone / Dev (frontend/)"]
    Next -->|"/api/* rewrite (BACKEND_URL)"| API["FastAPI :8000 (app/main.py)"]
    Next -.->|"Direct STREAM_BASE (:8000/api) SSE/Uploads/NL2SQL"| API
    Next -.->|"Unused rewrite /ws/*"| API
    API -->|"GET / redirects"| Static["Legacy app/static/ (BROKEN, unauth, Google Fonts)"]
    API --> Auth["app/auth (JWT HS256 + bcrypt + SQLite revoked_tokens)"]
    API --> Guard["app/security (guardrails, query_sanitizer, anomaly_detector)"]
    API --> Services["app/services (17 modules; watchdog unwired)"]
    API --> Agents["app/agents (9-node LangGraph, MemorySaver)"]
    Services --> SQLite[("data/eurekax.db (17 ORM + 1 orphan)")]
    Services --> Chinook[("data/chinook.sqlite (11 tables)")]
    Services --> Qdrant[("Qdrant :6333 or local qdrant_data/ (sih_documents, 0 rows)")]
    Services --> FS[("uploads/ + workspace/ + secure_storage/")]
    Services --> Ollama["Ollama :11434 (OFFLINE; qwen3:8b, coder:7b, vl:7b)"]
    Services -.->|"Optional external"| Ext["MySQL / MongoDB / Databricks / Docker"]
    Agents --> Services
```

---

## 2. Startup Sequence

1. **`app/main.py` module import:** Creates FastAPI app, registers 7 middlewares (LIFO), mounts 14 routers (`routes.py` ×3 + 11 routers) + legacy `/static` mount (`L493-497`).
2. **`lifespan()` startup (`app/main.py:58`):**
   - Calls `init_db()` → imports 8 modules to register 17 SQLAlchemy ORM tables in `data/eurekax.db` (`PRAGMA foreign_keys=ON` is **NOT** enabled).
   - Warms up `embedding_service._load_model()` (`bge-small-en-v1.5`) & `_load_sparse_model()` (`Qdrant/bm25`) in executor threads (**no `threading.Lock`**).
   - Checks `os.getenv("JWT_SECRET_KEY")` (**false warning** when key exists only in `.env`, since `load_dotenv()` is never called).
   - Initializes Qdrant collection (`vector_service.init_collection()` — silently falls back to local `qdrant_data/` on any Docker connection error).
   - Pings Ollama (`ollama_service.generate("ping")` if reachable — pins `qwen3:8b` with `keep_alive=-1` forever).
   - Starts `scheduler_service.start()` & `load_persisted_jobs()` (no-op silently when `APScheduler` is absent!).
3. **Frontend (`frontend/`):** `RootLayout` (`layout.tsx`) runs inline anti-flash theme script → `AppProviders` (`useKeyboardShortcuts`, `OfflineBanner`, `ToastContainer`) → page renders `<AuthGuard>`. *(Bug: 12 pages trigger API `useEffect`s before `AuthGuard` completes.)*

---

## 3. Request Lifecycle & Middleware Stack (Outer → Inner, LIFO)

```mermaid
flowchart LR
    Req["HTTP Request"] --> CORS["CORSMiddleware (allow_credentials + *)"]
    CORS --> Size["RequestSizeLimitMiddleware (fast-401 syntax + 52 MiB 413)"]
    Size --> GZip["StreamingAwareGZipMiddleware ('stream' in path)"]
    GZip --> Idem["idempotency_middleware (LEAKS cross-user!)"]
    Idem --> SecHdr["security_headers_middleware (no CSP/HSTS)"]
    SecHdr --> ReqID["request_id_middleware (X-Request-ID)"]
    ReqID --> Slow["SlowAPIMiddleware (in-memory IP)"]
    Slow --> Router["FastAPI Router + Depends(get_current_user)"]
```

**Notable architectural flaws in middleware:**
- Early `401`/`413` returns from `RequestSizeLimitMiddleware` bypass `security_headers_middleware`, `request_id_middleware`, and `SlowAPIMiddleware`.
- `idempotency_middleware` (`app/main.py:265`) keys solely on `method:path:idem_key` (no `user_id`, query, or body hash) — **cross-user response replay leak**.
- `dict(scope["headers"])` keeps only the last `Content-Length` if duplicated.
- `StreamingAwareGZipMiddleware` checks `"stream" in path` (substring match).

---

## 4. End-to-End Execution Flows

### 4.1 Auth & Protected API Flow
- `POST /api/auth/login` (10/min) → `bcrypt` verify → mints HS256 access (24h) + refresh (30d) JWTs (**no `jti`/`iss`/`aud`/`nbf`**) → frontend stores both + user JSON in `localStorage`.
- Protected request → `Authorization: Bearer <token>` → `get_current_user()` checks signature, expiry, `type="access"`, SQLite `revoked_tokens`, `User.is_active`.
- `POST /api/auth/refresh` rotates refresh token persistently. `POST /api/auth/logout` has **no auth dependency or rate limit** and persists SHA-256 of any arbitrary string.

### 4.2 Document Upload → RAG Query Flow
- `DocumentUpload` → direct `POST ${STREAM_BASE}/rag/upload` → `RequestSizeLimitMiddleware` (syntax-only `Bearer ` check + `52 MiB` cap) → `stream_upload_to_file` (1 MiB chunks, SHA-256, atomic rename) → sync extraction (blocking event loop) → post-extraction per-user SHA-256 dedup → `RecursiveCharacterTextSplitter(500, 50)` → sync BGE + BM25 → Qdrant upsert (`batch=100`, `page_count` dropped) → cleanup on any exception.
- `useChat` (RAG mode) → `POST ${STREAM_BASE}/rag/query/stream` → `guardrails.scan_input` → sync BGE/BM25 query embed → Qdrant RRF hybrid search (with `build_acl_filter` + `is_payload_accessible` post-filter; **no reranker**) → **yields raw unsanitized `search_results` BEFORE `sanitize_context_chunks()`!** → `spotlight_context()` → Ollama `/api/chat` NDJSON → SSE stream (**no `guardrails.scan_output`!**).

### 4.3 Multi-Agent Execution Flow (LangGraph)
```mermaid
flowchart TD
    S["START"] --> SUP["supervisor_node (LLM intent)"]
    SUP --> PLN["planner_node (output state['plan'] UNUSED!)"]
    PLN -->|"rag"| RAG["rag_agent_node"]
    PLN -->|"data"| DATA["data_agent_node"]
    PLN -->|"file (HITL pause)"| FILE["file_agent_node"]
    PLN -->|"code (HITL pause)"| CODE["code_agent_node"]
    PLN -->|"vision"| VIS["vision_agent_node"]
    PLN -->|"general"| GEN["general_agent_node"]
    RAG & DATA & FILE & CODE & VIS & GEN --> FIN["final_response_node"]
    FIN --> E["END"]
```
- Checkpointer: in-memory `MemorySaver()` keyed by un-scoped `thread_id` (default `"default_thread"` → **cross-user HITL hijack**).
- `interrupt_before=["file_agent", "code_agent"]` (omits `data_agent`). Non-streaming `/api/agent/run` fails to check `get_state().next` (returns `answer=""` silently).
- `tool_registry.py` is **not** called at runtime.

### 4.4 Failure Handling Patterns
- Consistent pattern of **swallowing errors silently** in UI (`catch {}` across 12+ pages, all 12 catches in `okf/page.tsx`) and backend (`vector_service` Docker→local fallback, `rag_agent` ignores `search_result["success"]`, `scheduler_service` missing `APScheduler`, `governance_router` MySQL errors, `routes.py` `/models`/`/rag/documents`/`/rag/stats` returning HTTP 200 empties).
- Several endpoints leak raw `str(e)` inside HTTP `500` responses (`routes.py`, `databricks_service.py`).

### 4.5 Future Independent AEGIS Integration Boundary
- Zero coupling today (`0` cross-imports). Future integration planned strictly via authenticated HTTP/PEP (`sdk/aegis_client` on `127.0.0.1:9000` with `X-AEGIS-Key`, fail-closed) at input, ingestion, RAG context, memory, tool authorization, delegation, and output boundaries.
