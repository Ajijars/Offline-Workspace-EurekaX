# EurekaX – Local LLM Assistant

**Fully offline AI & RAG workspace** combining local LLM inference (`Ollama`), document vector retrieval (`Qdrant` + `BGE` embeddings), a `LangGraph` multi-agent pipeline, RBAC governance, and a `Next.js` streaming web workspace.

- **Portfolio Case Study:** https://ajij-shaikh-portfolio.vercel.app/projects/eurekax-local-llm-assistant
- **Author Portfolio:** [Ajij Shaikh (`Shaikh Ajij Rafik`)](https://ajij-shaikh-portfolio.vercel.app/)
- **Project Status:** Completed (Local & LAN Offline Deployment Architecture)

---

## Problem Statement

Organizations handling sensitive financial, technical, or internal operational documents often cannot send proprietary data to external cloud LLM APIs. At the same time, generic local chat wrappers lack multi-step reasoning, structured SQL/CSV/MongoDB inspection, OCR ingestion, audit logging, and role-based access control.

EurekaX addresses this by running inference, embeddings, vector storage, governance, and sandboxed code execution entirely on local or LAN infrastructure.

---

## Key Features

- **Direct Local LLM Chat:** Streaming and standard inference via `Ollama` (`qwen3:8b` default) over FastAPI SSE endpoints (`/api/chat`, `/api/chat/stream`).
- **Document RAG Pipeline:** Upload PDF, DOCX, PPTX, TXT, CSV, or images (OCR via `PaddleOCR` / `Tesseract`), chunk text (`LangChain`), embed with `BAAI/bge-small-en-v1.5`, and index/query via `Qdrant` (`/api/rag/*`).
- **LangGraph Multi-Agent Workflow:** Supervisor + planner routing across specialized `rag`, `data`, `file`, `code`, `vision`, and `general` agents (`/api/agent/*`).
- **Security, Auth & Governance:** `bcrypt` password hashing (`passlib`), `HS256` JWT access/refresh tokens (`python-jose`), role-based permissions (`Admin` / `Employee`), audit logs, query sanitization, guardrails, anomaly detection, and `slowapi` rate limiting.
- **Data Catalog & Auto-Ingestion:** Watchdog background ingestion for CSV/XLSX/JSON files into configured SQL/MongoDB sources and catalog entries.
- **Standalone Client Mode (`client/`):** Pre-packaged LAN client scripts, TLS verification settings (`server_info.json`), and Next.js frontend configuration for multi-PC local networks.

---

## Architecture & Data Flow

```text
Next.js 16 / React 19 UI (Zustand State)
        │  HTTP / SSE / WebSocket
        ▼
FastAPI Backend (`app/main.py`)
  ├── Auth, Guardrails & Query Sanitizer (`app/auth`, `app/security`)
  ├── RAG & Embeddings (`LangChain` + `sentence-transformers` -> `Qdrant`)
  ├── Multi-Agent Graph (`LangGraph` -> `Ollama` LLM + Sandbox + `Data` / `File` / `Vision`)
  └── Governance, SQL & Document Catalog (`SQLAlchemy` / `aiosqlite` / `pymongo`)
```

---

## Verified Technology Stack

- **Backend (`requirements.txt`):** `Python 3.11+`, `FastAPI 0.115.0`, `Uvicorn 0.30.6`, `Pydantic v2`, `LangGraph 0.2.53`, `LangChain 0.3.7`, `langchain-ollama 0.2.2`, `qdrant-client 1.12.1`, `sentence-transformers 3.3.1`, `FastEmbed 0.8.1`, `pandas 2.2.3`, `PyPDF2`, `python-docx`, `python-pptx`, `pytesseract`, `SQLAlchemy[asyncio] 2.0.25`, `aiosqlite`, `pymongo 4.8.0`, `databricks-sql-connector`, `passlib[bcrypt]`, `python-jose`, `slowapi`, `tenacity`
- **Frontend (`frontend/package.json`):** `Next.js 16.3.4`, `React 19.2.8`, `TypeScript`, `Zustand 5.0.15`, `react-markdown`, `remark-gfm`, `lucide-react`
- **Infrastructure:** `Ollama` (`http://localhost:11434`), `Qdrant` (`docker-compose.yml` or local `qdrant_data/` fallback)

---

## Installation & Configuration

### 1. Prerequisites

- Python `3.11+`
- Node.js `18+`
- [Ollama](https://ollama.com/download)
- Docker (optional for `Qdrant` container and code sandbox)

### 2. Configure Environment Safely

Copy `.env.example` to `.env` (never commit `.env` to Git):

```powershell
Copy-Item .env.example .env
```

Generate a strong `JWT_SECRET_KEY` and set optional values (`OLLAMA_BASE_URL`, `EUREKAX_MYSQL_URL`, `EUREKAX_WATCHDOG_MYSQL_URL`, `DATABRICKS_*`, `MONGODB_URI`):

```powershell
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 3. Install & Run

```powershell
# Ollama model
ollama pull qwen3:8b
ollama serve

# Optional Qdrant container
docker compose up -d

# Backend API (localhost default; use --host 0.0.0.0 only for intentional LAN access)
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Next.js UI (in frontend/)
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000** (UI) and **http://localhost:8000/docs** (FastAPI OpenAPI docs).

---

## Security Notes

- `.env` is excluded via `.gitignore` and must never be committed.
- If `JWT_SECRET_KEY` is omitted from `.env`, `Settings` generates an ephemeral cryptographic random secret via `secrets.token_urlsafe(48)` instead of using a static default literal (configure a persistent `JWT_SECRET_KEY` in `.env` so sessions survive restarts).
- Optional MySQL governance/watchdog database connections read from `EUREKAX_MYSQL_URL`, `EUREKAX_WATCHDOG_MYSQL_URL`, and `EUREKAX_MYSQL_USER_PASSWORD` environment variables rather than embedded credentials.

---

## Screenshots

> No screenshots are currently stored in this repository. View the interactive 3-stage architecture diagram and full project breakdown in the [EurekaX Portfolio Case Study](https://ajij-shaikh-portfolio.vercel.app/projects/eurekax-local-llm-assistant).
