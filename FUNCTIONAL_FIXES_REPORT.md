# EurekaX — Functional Fixes Report

**Date:** 2026-12-22

1. **OKF Knowledge Graph (`/okf`, `okf_service.py`):**
   - `enrich_with_ai` maps UUIDs to human-readable node labels + spotlights graph context.
   - `okf/page.tsx`: re-attached wheel zoom on graph mount (`[0.25, 3]`), drag-vs-click threshold (`>4 px`), mutually exclusive side panels, fixed incoming edge arrow direction, replaced all `12` empty `catch {}` handlers with `pushToast` + `res.ok` checks, reset file import input `.value=''`, added **Add** button for `suggested_edges`, rendered `loading`, refreshed `stats`, delayed `URL.revokeObjectURL`, and removed unused imports.
2. **Notebook Workspace (`/workspace`, `notebook_service.py`, `workspace_router.py`):**
   - `delete()` removes orphaned `.versions_<id>/` snapshot directory.
   - `run_cell()` enforces `user_id`/`user_role`, SQL sanitizer/internal-table/RBAC/PII redaction, and merges only target cell on latest disk state (prevents clobbering concurrent edits).
   - `workspace/page.tsx`: `addCell` saves dirty edits before reload, `Back to List` awaits `saveNotebook()`, added `• Unsaved changes` indicator, confirmation dialogs on deletes, `encodeURIComponent` on IDs, and `try/catch` error toasts.
   - Removed unsupported `mongodb` cell type; added `404` guards and `201` on `add_cell`.
3. **Databases Page (`/databases`):**
   - Replaced hardcoded green SQL `"Connected"` badge with live `sqlStatus` derived from `/api/query/schema`.
   - Aligned `generateSql` `schema_context` string format, replaced unsafe default `sqlite_master` query with `SELECT 1 AS ok;`, added `encodeURIComponent`, toast feedback on clipboard copy, and removed unused `Trash2` import.
4. **SQL Editor (`/sql-editor`) & Monitoring (`/monitoring`):**
   - Replaced remaining `6` browser `alert()` calls in `sql-editor/page.tsx` with `pushToast`.
   - Fixed `monitoring/page.tsx` `System Resources` card to compute `degraded` when `disk_used_percent >= 90` (fixed TS2339 on missing `ram_percent`/`disk_percent`).
5. **SQL Service (`sql_service.py`):**
   - Fixed duplicate CSV table loading (loads `stem` once, applies SQLite authorizer post-load, runs `pd.read_csv`/`read_excel` via `asyncio.to_thread`).
   - Accurate `truncated` detection (`safe_max_rows + 1`), `try/finally engine.dispose()` in `get_schema()`.
6. **LLM & Graph (`llm_service.py`, `graph.py`, `routes.py`):**
   - Fixed final thinking-chunk truncation bug (`streamed_content + "</think>"`).
   - Non-stream `run_agent_workflow` surfaces `paused=True` and `pending_node` on HITL pause; stream resume preserves `seen_steps` (no duplicate step emission).
   - Expanded `_ALLOWED_AGENT_EXTENSIONS` (`.bmp`, `.tiff`, `.tif`, `.gif`).
7. **Frontend Core (`frontend/src/**`, `frontend/Dockerfile`):**
   - Removed missing `COPY /app/public ./public` from `frontend/Dockerfile`.
   - Updated ~39 frontend files: conversation persistence in `useChat.ts`, `ChatHeader` GB unit fix, `WelcomeScreen` mode override arg, `ChatInput` stop hook, shared `_refreshPromise` in `auth.ts`, `resilientFetch`, `types`, stores, and lint cleanup (`66 → 41` warnings, `0` errors).
8. **Startup & Scheduler (`run.ps1`, `scheduler_service.py`, `pipeline_service.py`):**
   - Removed legacy `client/` partial-sync block from `run.ps1` and restored **UTF-8 BOM (`EF BB BF`)** verified by PS 5.1 & PS 7 parsers.
   - Corrected `scheduler_service.py` docstring (no fake fallback timer) and logs warning when `APScheduler` is absent; removed unsupported `notebook` schedule type; switched `delete_schedule`/`toggle_schedule` to `get_job()`.
9. **Database Config (`app/db/database.py`, `app/main.py`):**
   - Honors `get_settings().DATABASE_URL` and attaches SQLite `PRAGMA foreign_keys=ON` + `PRAGMA busy_timeout=5000`.
   - `app/main.py` checks `.env` for `JWT_SECRET_KEY` (stops false startup warning).
