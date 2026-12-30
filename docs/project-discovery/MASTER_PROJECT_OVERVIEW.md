# EurekaX — Master Project Overview

**Audit Date:** 2026-12-21  
**Project Root:** `C:\EurekaX_Offline_Workspace\EurekaX`  
**Git State:** Branch `main` @ `78634d5` + `113` dirty paths + pre-existing staged `D  .env` (remotes: `origin` → `Offline-Workspace-EurekaX.git`, `eureka-backup` → `EurekaX_Offline_Industry_Workspace`)  
**Sibling External Project (Strictly Independent):** `C:\AEGIS` (zero cross-imports; documented separately in its own `docs/project-discovery/`)  
**Workspace Hygiene:** `C:\Offline_Workbench_Copy` confirmed absent (`False`).

---

## 1. Identity, Purpose & Target Users

- **Product Name:** EurekaX — Offline-First Enterprise AI Assistant & Productivity Workspace (`app/__init__.py`: `4.0.0`; `frontend/package.json`: `0.1.0`; legacy `app/static/index.html`: `v3.0.0`).
- **Problem Solved:** Provides air-gapped / local-first organizations and workstation users with conversational AI, document RAG, multi-agent task execution, SQL/MongoDB/Databricks exploration, ETL pipelines, Jupyter-style notebooks, knowledge graphs (OKF), RBAC, and audit logging without sending data to cloud LLM APIs.
- **Target Users:** Internal administrators (`admin` role) and employees (`employee` role) on a single workstation or local LAN.
- **What It Claims to Do vs. What It Actually Does:**
  - *Claims (`README.md`, `PROJECT_OVERVIEW.md`):* Full offline multi-agent workspace with Docker-sandboxed Python, APScheduler cron fallback, encrypted DB credentials, WebSocket chat, Ctrl+K palette, security policy CRUD, and `20/20` static routes.
  - *Actual implementation (verified in source):* Core FastAPI/Next.js/SQLite/Qdrant/LangGraph stack IS built and `35/35` backend unit/integration tests pass. However: live Ollama/Docker daemons are offline; `run.ps1` has **2 fatal PS 5.1 parse errors** (missing UTF-8 BOM); `APScheduler` is missing from `venv` with **no** fallback timer; `frontend/Dockerfile` breaks (`public/` missing); WebSocket `/ws/chat/{session_id}` has **zero** frontend callers; `Ctrl+K` only focuses search boxes on 2 pages; `/security` is read-only; `DataSource.connection_config` is plaintext JSON; `chat` never persists messages to `/api/conversations`; legacy unauthenticated `app/static/` (still mounted at `/`) loads Google Fonts CDNs; and multiple critical security bugs exist (see `SECURITY_AUDIT.md`).

---

## 2. Verified Technology Stack

| Layer | Technology / Exact Verified Version | Evidence |
|---|---|---|
| Backend runtime | Python `3.11.9` (`venv\pyvenv.cfg` still references `C:\SIH_Project\venv`) | Direct check |
| Web framework | FastAPI `0.115.0`, Uvicorn `0.30.6`, Starlette `0.38.6`, Pydantic `2.9.2`, `slowapi==0.1.9`, `python-multipart==0.0.12` | `pip list`, `requirements.txt` |
| Auth | `python-jose==3.3.0` (HS256 JWT), `bcrypt==4.0.1`, SQLite `revoked_tokens` | `app/auth/security.py` |
| Relational DB | SQLite via `SQLAlchemy==2.0.25` + `aiosqlite==0.19.0` (`data/eurekax.db`, `17` ORM tables + `1` orphan `sample_products`; `PRAGMA foreign_keys` NOT enabled) | `app/db/database.py`, live PRAGMA |
| Vector DB | `qdrant-client==1.12.1` (Docker `:6333` with silent fallback to local `qdrant_data/`, collection `sih_documents`, `384`-dim Cosine + sparse `"sparse"`, currently **`0` rows**) | `app/services/vector_service.py`, `meta.json` |
| Embeddings | Dense: `sentence-transformers==3.3.1` (`BAAI/bge-small-en-v1.5`, `torch==2.14.0`, `transformers==4.57.6`); Sparse: `fastembed==0.8.1` (`Qdrant/bm25`) | `app/services/embedding_service.py`, `pip list` |
| Multi-agent / Chunking | `langgraph==0.2.53` (`MemorySaver`), `langchain-text-splitters` (`langchain==0.3.7` still in `venv`, removed from `requirements.txt`) | `app/agents/graph.py`, `rag_service.py` |
| LLM Runtime | Ollama (`:11434`, REST `/api/tags`, `/api/chat`; `qwen3:8b`, `qwen2.5-coder:7b`, `qwen2.5vl:7b` on disk, **daemon offline**) | `app/services/llm_service.py` |
| Doc parsing / OCR | `PyPDF2==3.0.1`, `python-docx==1.1.2`, `python-pptx==1.0.2`, `pytesseract==0.3.13`, `pdf2image`, `Pillow`; optional `PaddleOCR` (**not installed**) | `app/services/document_service.py` |
| Data / External DBs | `pandas==2.2.3`, `openpyxl==3.1.5`, `duckdb==1.5.5`, `pymongo==4.8.0`, `PyMySQL==1.2.0`, `databricks-sql-connector` (in `requirements.txt`; not verified installed in short check) | `pip list`, `requirements.txt` |
| Background / Watch | `APScheduler==3.10.4` (declared, **NOT installed**); `watchdog==6.0.0` (installed, **undeclared** in `requirements.txt`, **unwired**) | `pip list`, `requirements.txt` |
| Frontend | Next.js `16.3.4` (App Router, `output: "standalone"`), React `19.2.8`, TypeScript `^5` (`strict: true`), Zustand `5.0.15`, `react-markdown` `10.1.0`, `remark-gfm` `4.0.1`, `lucide-react` `1.39.0`, ESLint `^9` | `frontend/package.json` |
| Deployment | `run.ps1` (**BROKEN** — 2 PS 5.1 parse errors), `run.bat`, single-stage backend `Dockerfile`, multi-stage `frontend/Dockerfile` (**BROKEN** — missing `public/`), `docker-compose.yml` (`127.0.0.1` bindings) | Direct checks |

---

## 3. Entry Points

- **Backend API:** `uvicorn app.main:app --host 127.0.0.1 --port 8000` (`app/main.py`)
- **Frontend UI:** `cd frontend && npm run dev -- -H 127.0.0.1` or standalone `.next/standalone/server.js` (`frontend/src/app/layout.tsx`)
- **Windows Launcher:** `run.bat` → `run.ps1` *(currently fails PS 5.1 parse due to missing UTF-8 BOM)*
- **Docker Compose:** `docker-compose.yml` (`backend`, `frontend`, `ollama`, `qdrant`; commented `mysql`)
- **Legacy Unauthenticated UI:** `GET /` redirects to `/static/index.html` (`app/static/js/app.js`, broken by auth)
- **Drifted Legacy Fork:** `client/` (partially synced on `run.ps1` startup; `662.24 MB`, obsolete & unsafe)

---

## 4. Development Stage & Overall Health

- **Stage:** Feature-rich Pre-Production MVP (`35/35` automated backend tests pass; `tsc 0`, `eslint 0 err / 57 warn`, `next build 19 routes` pass), **NOT production-ready**.
- **Top Blockers:** Unsandboxed `python -I` fallback when Docker is offline; cross-user file/RAG/notebook ACL bypass via `file_agent`; internal SQLite table exposure & plaintext MySQL password logging to `query_history`; cross-user `idempotency_middleware` cache leak & `thread_id` HITL hijack; `rag_service` quarantined-chunk leak; broken `run.ps1` & `frontend/Dockerfile`; missing `APScheduler` & stale `venv`; unredacted PII on SSE streams; `113` dirty Git paths + staged `D  .env`.
