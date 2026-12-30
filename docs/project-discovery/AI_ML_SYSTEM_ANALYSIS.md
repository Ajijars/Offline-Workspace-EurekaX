# EurekaX — AI, ML, RAG, Agents & Automation Analysis

**Audit Date:** 2026-12-21  
**Runtime Reality:** Ollama daemon (`:11434`) & Docker daemon are **offline** — live LLM generation/streaming/vision/agent E2E are `NOT TESTED`. Dense `BAAI/bge-small-en-v1.5` and sparse `Qdrant/bm25` load from local HuggingFace/fastembed cache (missing `local_files_only=True`).

---

## 1. Local LLM Layer (`app/services/llm_service.py`)

- **Models on disk (Ollama manifests, per prior verification):** `qwen3:8b`, `qwen2.5-coder:7b`, `qwen2.5vl:7b`.
- **Actual REST calls:** `GET /api/tags` (health + list) and `POST /api/chat` (generate + stream). **Missing:** `/api/pull`, `/api/delete`, `/api/show`, `/api/ps`, VRAM unload (`keep_alive: 0`).
- **Critical flaws:**
  - `_build_messages()` (`L326`) permits `"system"` role from untrusted `conversation_history`.
  - Hardcoded `"keep_alive": -1` and `num_gpu: 999, main_gpu: 0` permanently pin ~5.5 / 6 GB VRAM.
  - `generate_stream()` sets `think: True` for `"qwen3"` models (`L207`) and drops final thinking text when `done=True` (`L256`); `generate()` ignores `think`/`thinking`.
  - Only `_post_chat()` uses `@retry` (3 attempts × `read=600s` → up to ~30 min hang!). New `httpx.AsyncClient` created on every request.
  - `list_models()` returns `size` in **GB** (matches `Sidebar.tsx`, breaks `ChatHeader.tsx` dividing by `1024**3`).

---

## 2. Embeddings & RAG Pipeline (`embedding_service.py`, `document_service.py`, `vector_service.py`, `rag_service.py`)

- **Real execution vs. mocks:** All embeddings, chunking (`RecursiveCharacterTextSplitter`, 500/50 chars), and Qdrant RRF hybrid retrieval are **real** (no mocks in production code). However, `sih_documents` currently has **`0` vectors**.
- **Document formats supported:** `.pdf` (PyPDF2 + OCR `<50` chars), `.docx`, `.pptx`, `.txt`, `.md`, `.csv`, `.json`, `.html`/`.htm`. *(Dead `.doc`/`.ppt` branches remain; images/xlsx are agent-only; encrypted PDFs unhandled; `PaddleOCR` not installed/declared.)*
- **Retrieval pipeline:** Dense BGE (384-dim, query prefix) + Sparse BM25 (`Qdrant/bm25`, no prefix) → Qdrant `FusionQuery(Fusion.RRF)` (`limit=top_k`, prefetch `top_k*2`) → `is_payload_accessible` post-filter → `sanitize_context_chunks` → `spotlight_context`.
- **Missing / broken in RAG:**
  - **No reranker** (cross-encoder or LLM) and **no `min_score` cutoff**.
  - **Quarantined-chunk leak & citation shift (`rag_service.py:224-228, 288, 302`):** Returns raw `search_results` (even quarantined ones!) and yields them *before* sanitizing in stream; `[Source 1]` re-numbering mismatches UI chips.
  - **`compare_documents`** skips `sanitize_context_chunks()` and caps at 24k chars raw.
  - **Flattened conversation history** inside user prompt (`_build_rag_prompt`, role-spoofing risk).
  - **Dedup runs AFTER full disk write + PDF/OCR extraction**; `page_count` dropped by `vector_service`.
  - **Event-loop blocking:** All 13 `async def` Qdrant methods, all `embedding_service` calls, and all `document_service` extractors/OCR run synchronously.
  - **Dead `@retry`** in `vector_service.py:97-98,634-635`; silent Docker→local `qdrant_data/` split-brain fallback; deprecated `.search()`.

---

## 3. Multi-Agent System & Tool Execution (`app/agents/*`)

- **Graph:** **9 nodes** (`supervisor`, `planner`, `rag_agent`, `data_agent`, `file_agent`, `code_agent`, `vision_agent`, `general_agent`, `final_response`).
- **Memory & Planning:** `MemorySaver()` (in-memory only, lost on restart, un-scoped `thread_id`). **`state["messages"]` and `state["plan"]` are dead** — `planner_node` burns an extra LLM call per query whose output no agent reads! `state["error"]` is never written.
- **HITL:** `interrupt_before=["file_agent", "code_agent"]` (omits `data_agent`). Non-streaming `/api/agent/run` silently returns `answer=""` on pause! Resume drops caller `metadata` and re-emits duplicate steps (`seen_steps=0`).
- **Tool Registry (`tool_registry.py`):** 9 declarative `ToolSpec` entries (`search_documents`, `read_file`, `write_file`, `list_files`, `analyze_data`, `execute_python`, `extract_image_text`, `query_databricks`, `execute_catalog_query`). **`get_tool()` has 0 callers** — zero runtime enforcement! Missing `get_catalog_context`. `file_agent` uses `"path"` instead of `"file_path"`/`"directory"`.
- **Tool Safety Gaps:**
  - `execute_python`: silent **`python -I` unsandboxed host RCE fallback** when Docker offline; Docker mounts whole `sandbox/`.
  - `file_agent` / `data_agent` / `vision_agent`: **cross-user R/W across `uploads/` and `workspace/`** (including `notebooks/*.json`).
  - `catalog_tool`: leaks all schemas; zero dataset RBAC/audit/PII scan.
  - `vision_agent`: no OCR prompt-injection scan; `PaddleOCR` re-instantiated every call; `.bmp/.tiff/.gif` rejected at API upload.
  - `code_agent` / `data_agent` / `file_agent`: zero indirect prompt-injection scanning of tool outputs.

---

## 4. OKF Enrichment & Automation (`okf_service.py`, `pipeline_service.py`, `scheduler_service.py`, `watchdog_service.py`)

- **OKF AI Enrich (`okf_service.py:497-541`):** Feeds raw UUIDs (`source_node_id`/`target_node_id`) instead of node labels in `edge_descs`; no input/output guardrails; hardcodes `/no_think`; caps `[:20]`/`[:10]`.
- **Pipelines (`pipeline_service.py`):** Sequential `query` (SQL only, no MongoDB!), `python` (not `transform`), and **`notify` (log-only placeholder)**. Rows are discarded between steps (no ETL data passing). Crashes leave `status="running"`.
- **Scheduler (`scheduler_service.py`):** Docstring promises in-memory fallback — **none exists!** `APScheduler` is not installed in `venv` (jobs silently sit in SQLite and never fire). `job_type="notebook"` accepted by API, always fails. No perm re-check on revoked tables.
- **Watchdog (`watchdog_service.py`):** **0 callers** (completely unwired); `watchdog` missing from `requirements.txt`; destructive `if_exists="replace"` (MySQL) & `delete_many({})` (MongoDB).
