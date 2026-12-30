# EurekaX — Developer Guide

> **2026-12-22 Remediation Note:** See [`REMEDIATION_REPORT.md`](REMEDIATION_REPORT.md), [`SECURITY_REMEDIATION_REPORT.md`](SECURITY_REMEDIATION_REPORT.md), and [`TESTING_RESULTS.md`](TESTING_RESULTS.md) for current defaults (`ALLOW_UNSANDBOXED_PYTHON=False`, `DATA_SOURCE_ENCRYPTION_KEY`, `run.ps1` UTF-8 BOM, fail-closed `execute_python`, SQLite authorizer).

**Project Root:** `C:\EurekaX_Offline_Workspace\EurekaX`

## 1. Local Setup (Safe Invocation)

> Use `.\venv\Scripts\python.exe -m ...` directly until `venv` is rebuilt (avoids stale `C:\SIH_Project\venv` references inside `activate.bat`).

```powershell
Set-Location "C:\EurekaX_Offline_Workspace\EurekaX"
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m compileall -q app scripts tests
```

Configure `.env` from `.env.example` (never commit `.env`):
- `APP_HOST=127.0.0.1` (localhost-safe default; override explicitly for LAN/container use).
- `QDRANT_COLLECTION_NAME=sih_documents` (matches existing `qdrant_data/meta.json`).
- Generate persistent `JWT_SECRET_KEY`: `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

## 2. Running Locally

```powershell
# Backend (localhost default)
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# Frontend (localhost default)
Set-Location "C:\EurekaX_Offline_Workspace\EurekaX\frontend"
npm run dev -- -H 127.0.0.1

# One-click launcher (UTF-8 BOM fixed for PowerShell 5.1)
.\run.ps1
```

## 3. Running Tests & Static Checks

```powershell
Set-Location "C:\EurekaX_Offline_Workspace\EurekaX"
.\venv\Scripts\python.exe -m unittest tests/test_production_checks.py tests/test_master_features.py -v

Set-Location "C:\EurekaX_Offline_Workspace\EurekaX\frontend"
npx tsc --noEmit
npm run lint
npm run build
```

## 4. Key Architecture Conventions

- **Canonical dirs only:** `app/` and `frontend/`. Do NOT edit or rely on legacy `client/`.
- **Authorization at the boundary:** All RAG routes must pass `user_id` & `user_role` to `vector_service`. Never skip `query_sanitizer` for SQL.
- **Upload safety:** Always stream via `stream_upload_to_file()` in `app/services/document_service.py` — never call unbounded `await file.read()`.
- **Database backups:** Always back up `data/eurekax.db` and `qdrant_data/` before migrations or collection renames.
