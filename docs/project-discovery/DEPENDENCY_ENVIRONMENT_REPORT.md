# EurekaX — Dependency & Environment Report

**Audit Date:** 2026-12-21  
**Note:** Only `.env` **key names** were inspected — zero secret values read or logged.

---

## 1. Runtime Versions & Environment Health

| Component | Verified Value | Status / Issue |
|---|---|---|
| Python (`venv`) | `3.11.9` (`C:\EurekaX_Offline_Workspace\EurekaX\venv`) | **Stale path:** `venv\pyvenv.cfg:5` & `activate.bat` reference `C:\SIH_Project\venv` |
| `pip check` | `No broken requirements found.` | `PASS` (pip `24.0`, latest notice `26.3.1`) |
| Node / Next.js | Next `16.3.4`, React `19.2.8`, React-DOM `19.2.8`, TypeScript `^5`, ESLint `^9` | `PASS` (`tsc 0`, `next build` 19 routes) |
| Ollama | `0.40.15` (models on disk: `qwen3:8b`, `qwen2.5-coder:7b`, `qwen2.5vl:7b`) | **Daemon offline** (`127.0.0.1:11434`) |
| Docker | CLI installed | **Daemon offline** (`execute_python` falls back to `python -I`) |
| Tesseract / Poppler | Optional OCR fallback | Not verified live |

---

## 2. Python Dependency Drift (`requirements.txt` vs. Actual `venv` vs. Imports)

| Package | In `requirements.txt`? | In `venv`? | Imported in `app/`? | Issue |
|---|---|---|---|---|
| `APScheduler==3.10.4` | Yes | **NO** | Optional (`scheduler_service.py`) | **FAIL:** Cron schedules silently never fire (no fallback!) |
| `watchdog==6.0.0` | **NO** | Yes | **Yes** (`watchdog_service.py:13-14`) | Clean install from `requirements.txt` cannot import `watchdog_service` |
| `paddleocr` / `paddlepaddle` | **NO** | **NO** | Optional (`document_service.py`, `tools.py`) | Docs claim PaddleOCR available; actually absent |
| `aiofiles==24.1.0` | Removed | Yes (leftover) | No | Unused leftover in `venv` |
| `langchain==0.3.7` | Removed | Yes (leftover) | No | Unused leftover in `venv` |
| `langchain-community==0.3.7` | Removed | Yes (leftover) | No | Unused leftover in `venv` |
| `langchain-ollama==0.2.2` | Removed | Yes (leftover) | No | Unused leftover in `venv` |
| `requests` | **NO** | Unknown | `scratch/test_pipeline*.py` only | Only used by obsolete scratch scripts |
| `duckdb==1.5.5`, `PyMySQL==1.2.0` | Check pinned | Yes | Indirect/optional | Installed in `venv`; `PyMySQL` not pinned explicitly |
| Core stack (`fastapi==0.115.0`, `uvicorn==0.30.6`, `pydantic==2.9.2`, `SQLAlchemy==2.0.25`, `aiosqlite==0.19.0`, `qdrant-client==1.12.1`, `sentence-transformers==3.3.1`, `fastembed==0.8.1`, `langgraph==0.2.53`, `torch==2.14.0`, `transformers==4.57.6`, `PyPDF2==3.0.1`, `python-docx==1.1.2`, `python-pptx==1.0.2`, `pytesseract==0.3.13`, `pandas==2.2.3`, `openpyxl==3.1.5`, `pymongo==4.8.0`, `bcrypt==4.0.1`, `python-jose==3.3.0`, `slowapi==0.1.9`, `python-multipart==0.0.12`, `cryptography==50.0.1`, `httpx==0.27.2`) | Mostly | Yes | Yes | `PyPDF2==3.0.1` is deprecated (superseded by `pypdf`); `torch==2.14.0` + `transformers==4.57.6` + `sentence-transformers==3.3.1` heavy offline footprint |

---

## 3. Environment Variables & Config Drift

**Keys present in `.env` (32 keys, names only):** `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `APP_TITLE`, `APP_VERSION`, `APP_HOST`, `APP_PORT`, `QDRANT_HOST`, `QDRANT_PORT`, `QDRANT_COLLECTION_NAME`, `EMBEDDING_MODEL`, `EMBEDDING_DIMENSION`, `CHUNK_SIZE`, `CHUNK_OVERLAP`, `RAG_TOP_K`, `UPLOAD_DIR`, `MAX_FILE_SIZE_MB`, `TESSERACT_CMD`, `SANDBOX_DIR`, `WORKSPACE_DIR`, `MAX_AGENT_ITERATIONS`, `AGENT_TIMEOUT_SECONDS`, `DATABRICKS_HOST`, `DATABRICKS_TOKEN`, `DATABRICKS_HTTP_PATH`, `DATABRICKS_CATALOG`, `DATABRICKS_SCHEMA`, `MONGODB_URI`, `MONGODB_DEFAULT_DB`, `JWT_SECRET_KEY`, `JWT_ALGORITHM`, `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `JWT_REFRESH_TOKEN_EXPIRE_DAYS`.

**Verified Config Mismatches:**
1. `AGENT_TIMEOUT_SECONDS`: `.env.example` = `120` vs `app/config.py:63` = `600`.
2. `DATABASE_URL`: defined in `app/config.py:93`, **ignored** by `app/db/database.py:19`, missing from `.env.example`.
3. `CORS_ORIGINS`: defined in `app/config.py`, missing from `.env.example`.
4. `EUREKAX_BIND_IP`: used in `docker-compose.yml`, missing from `.env.example`.
5. `EUREKAX_MYSQL_URL` / `EUREKAX_MYSQL_USER_PASSWORD` / `EUREKAX_WATCHDOG_MYSQL_URL` / `MONGODB_DEFAULT_DB`: read via `os.getenv()` (**NOT `Settings`**), and `load_dotenv()` is never called — so `.env`-only values are silently invisible!
6. `JWT_SECRET_KEY`: `app/main.py:151` checks `os.getenv("JWT_SECRET_KEY")`, producing a false startup warning when the key is stored in `.env`.
7. Frontend proxy var: `PROJECT_OVERVIEW.md` says `SERVER_IP`; actual `next.config.ts` reads `BACKEND_URL` (and `constants.ts` reads `NEXT_PUBLIC_STREAM_BASE`).
8. Untracked env files in obsolete `client/`: `client/config/.env` (NOT ignored by `client/.gitignore`!), `client/config/.env.client`, `client/frontend/.env.local`.

---

## 4. Startup, Build & Test Commands

- **Backend (working):** `.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`
- **Windows launcher (`run.bat` → `run.ps1`):** **CURRENTLY BROKEN** (2 PS 5.1 parse errors, no UTF-8 BOM)
- **Frontend dev:** `cd frontend; npm run dev -- -H 127.0.0.1`
- **Frontend build/check:** `cd frontend; npx tsc --noEmit; npm run lint; npm run build`
- **Backend tests:** `.\venv\Scripts\python.exe -m unittest tests/test_production_checks.py tests/test_master_features.py -v`
- **Docker Compose:** `docker compose config` passes (`127.0.0.1` bindings); **`docker compose build` frontend WILL FAIL** (`frontend/Dockerfile:31` missing `public/`).
