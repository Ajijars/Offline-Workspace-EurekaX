# EurekaX — Deployment Guide

## 1. Local Workstation Deployment (Default, Offline-First)

1. Start Ollama (`ollama serve`) so `http://127.0.0.1:11434` serves locally installed models (`qwen3:8b`, `qwen2.5-coder:7b`, `qwen2.5vl:7b`).
2. Copy `.env.example` → `.env`, set persistent `JWT_SECRET_KEY`, keep `APP_HOST=127.0.0.1` and `QDRANT_COLLECTION_NAME=sih_documents`.
3. Rebuild `venv` cleanly when offline wheels/network are available (`python -m venv venv && .\venv\Scripts\python.exe -m pip install -r requirements.txt` — installs `APScheduler==3.10.4` too).
4. Launch via `.\run.ps1` (or `run.bat`) — binds FastAPI to `127.0.0.1:8000` and Next.js to `127.0.0.1:3000` with localhost-only `OLLAMA_ORIGINS`.
5. For lower RAM usage, serve the production frontend build (`node frontend\.next\standalone\server.js`) instead of `npm run dev`.

## 2. Docker Compose Deployment

```powershell
Set-Location "C:\EurekaX_Offline_Workspace\EurekaX"
docker compose up -d --build
```
- By default, `docker-compose.yml` binds host ports to **`127.0.0.1`** (`8000`, `3000`, `11434`, `6333`, `6334`).
- For **intentional LAN deployment**, set `$env:EUREKAX_BIND_IP="0.0.0.0"` and configure `CORS_ORIGINS` + TLS reverse proxy (never expose plain HTTP/unprotected admin ports to untrusted networks).

## 3. Backup & Recovery

- **SQLite:** Back up `data/eurekax.db` while stopped (or via SQLite `.backup`). Verify with `PRAGMA integrity_check`.
- **Qdrant:** Snapshot or copy `qdrant_data/` while backend is stopped. Keep `QDRANT_COLLECTION_NAME=sih_documents` unless performing an explicit backup + reindex migration.
- **Notebooks & Uploads:** Back up `workspace/notebooks/` (includes `.versions_*/`) and `uploads/`.
- **Legacy Qdrant ACL Backfill:** Admins can tag pre-ACL legacy points without re-embedding via `POST /api/rag/admin/backfill-acl`.

## 4. Production Readiness Prerequisites

- Rebuild `venv`, install `APScheduler==3.10.4`, retire `client/` & `client_repo_temp/`, audit Git history for previously committed `.env`, run Docker/gVisor for `execute_python`, and terminate TLS in front of FastAPI + Next.js.
