# EurekaX — Unused, Duplicate & Obsolete Code Inventory

**Audit Date:** 2026-12-21  
**Policy:** Discovery only — **nothing deleted or modified in this phase.**

---

## 1. Obsolete / Abandoned Files & Directories

| Path | Classification | Evidence | Risk / Action |
|---|---|---|---|
| `client/` (`137` files, `662.24 MB`, incl. `node_modules` `424.79 MB`, `.next` `235.58 MB`, empty `aws/`, 4 stray `.pyc`, untracked `client/config/.env`) | `OBSOLETE CANDIDATE` / `DUPLICATED` | `0` runtime refs from active app; `40` diverged backend & `33` diverged frontend files; unauth routes & security regressions; only `run.ps1` partial-syncs 8 files | Confirm no LAN PC uses it; audit/rotate `client/config/.env`; archive/delete & strip `run.ps1` sync |
| `..\client_repo_temp\` (sibling outside repo, `0.82 MB`, 2 commits) | `OBSOLETE CANDIDATE` | Older Sept 18–22 snapshot of `Offline-workbench-copy.git` (`e985cc4`, `f99516a`) | Port `next.config.ts` HTTPS/security headers if LAN mode needed, then archive |
| `app/static/` (`index.html`, `css/styles.css`, `js/app.js`) | `OBSOLETE CANDIDATE` / `DUPLICATED` | Legacy v3.0 HTML UI still mounted at `/`; `0` auth headers on 10 fetches (`401`), fake `uploadAgentFiles`, Google Fonts CDN | Unmount `/static` & redirect `/` cleanly |
| `scratch/` (`6` scripts; `3` tracked in Git!) | `OBSOLETE CANDIDATE` | `0` refs in repo; all 6 broken/unauth; `test_endpoints.py:25,31` has `admin123`/`employee123`; `test_pipeline_auth.py` uses bogus ORM kwargs | `git rm` tracked scripts & delete folder |
| `sandbox/_agent_exec.py` (`20` B) | `OBSOLETE CANDIDATE` | Leftover `print('hello world')` | Safe to remove (gitignored) |
| `uploads/` (`17` files, **12 exact SHA-256 duplicates**, only 5 unique) | `DUPLICATED` (runtime data) | Real personal resumes & academic reports while Qdrant `sih_documents` has `0` points | Owner review before deleting PII/test files |
| `workspace/agent_files/` (`7` files incl. 2 dup PNGs & 1 dup resume) | `DUPLICATED` (runtime data) | Identical byte sizes/names for screenshots, QR codes, resume | Owner review |
| `PROJECT_OVERVIEW.md` (`38 KB`, `653` lines) | `OBSOLETE CANDIDATE` | Heavily drifted legacy presentation doc (12+ contradictions vs code) | Archive to `docs/archive/` |
| `data/csv,excel,json,mongodb,sql/` (5 empty dirs) & `sample_products` table (3 rows) | `UNUSED CANDIDATE` | Empty directories; unreferenced DB table | Keep/document until owner confirms |

---

## 2. Unused Modules, Routes, Functions, Exports & Imports

- **Whole unused module:** `app/services/watchdog_service.py` (**0 callers**, `watchdog` missing from `requirements.txt`, destructive writes).
- **Dead / unreferenced API routes (0 UI/static/test hits):** `WS /ws/chat/{session_id}` (only `_stream_rag` unit-tested), `POST /api/db/mongodb/aggregate`, `POST /api/query/mongodb`, `POST /api/security/scan/input`, `POST /api/security/scan/output`.
- **Backend-only unused functions/vars/branches:**
  - `app/auth/security.py`: `get_optional_user`, `require_employee_or_above`.
  - `app/agents/tool_registry.py`: `get_tool()` (0 callers — entire enforcement layer missing!).
  - `app/agents/planner.py`: `state["plan"]` output never read (wasted LLM call!).
  - `app/agents/state.py`: `messages`, `plan`, `error`.
  - `app/agents/file_agent.py`: `file_paths`, `operation`.
  - `app/api/schemas.py`: `HealthResponse` (flat shape unused by nested `/api/health`).
  - `app/api/routes.py`: `Request` import, `last_event_id` header.
  - `app/api/ws_router.py`: `_active_sessions` (write-only dict).
  - `app/security/anomaly_detector.py`: `MAX_QUERIES_PER_HOUR=500`, `query_count_1h`.
  - `app/services/catalog_service.py`: `get_source()`, `update_lineage()`.
  - `app/services/document_service.py`: dead `.doc`/`.ppt` branches (`L245,247`), unreachable `else` (`L259`).
  - `app/services/sql_service.py`: module `import json` (`L8`, shadowed at `L68`).
  - `app/services/audit_service.py`: `ip_address` param (never passed by any caller).
  - `app/services/vector_service.py`: dead `@retry` decorators (`L97-98,634-635`); `page_count` dropped.
  - `app/config.py`: `DATABASE_URL` (ignored by `database.py`).
  - `Permission.access_level` (`read`/`write`/`admin` stored, never enforced).
- **Frontend unused files/exports/imports:**
  - Unreachable component: `TypingIndicator.tsx`.
  - Unused exports: `chatGenerate`, `ragQuery`, `runAgent` (`api.ts`); `makeResilientAuthFetch` (`resilientFetch.ts`); `getMe`, `changePassword` (`auth.ts`); `MAX_FILE_SIZE_MB` (`constants.ts`); `clearAgentFiles`, `setSidebarOpen` (`appStore.ts`); `setLoading`, `clear` (`authStore.ts`); `SSEChatChunk`, `SSERAGChunk`, `SSEAgentChunk` (`types.ts`); `stopStreaming` (`useChat.ts`).
  - Unused imports (`11` total `no-unused-vars` warnings remain, incl. `okf/page.tsx`: 8 icons; `databases/page.tsx`: `Trash2`).
  - Dead CSS: `.ambient-orb`, `.modal-overlay`.

---

## 3. Duplicated Implementations

1. **`app/api/database_router.py` vs. `app/api/query_router.py`:** Overlapping SQL execution, SQL history, and MongoDB browse/query/aggregate endpoints with divergent response shapes, status codes, and security checks.
2. **Backend helpers:** `_utcnow` / `_uuid` across 7 modules; `_serialize_row` (`sql_service` vs `databricks_service` missing `Decimal`); `CronTrigger` 5-field parsing (4×); `vector_service.get_collection_stats` vs `get_collection_info`; `"MySQL" in description` heuristic (`catalog_tool` vs `governance_router`); `_get_permitted_entry_ids` inlined in `database_router`/`query_router`; `route_to_agent` vs `graph.py` edge map.
3. **Frontend helpers:** `generateSql` (`databases` vs `sql-editor`, divergent `schema_context`); `getModels()` + model selector + `<ThemeToggle>` (`Sidebar` vs `ChatHeader`, conflicting GB vs bytes unit & duplicate `#theme-toggle-btn`); `decodeJWTPayload` (`auth.ts` vs `authStore.ts`); 3 auth-fetch wrappers (`authFetch`, `fetchDirectWithAuth`, `makeResilientAuthFetch`); `getTimeAgo` (`admin-home` vs `history`); Blob download (`csv.ts` vs `history`/`okf`); local `API_BASE`/`StatusBadge`/`TAG_COLORS`; source loading; duplicate `@keyframes spin`, `typing-bounce`, `.sql-result-meta` in `globals.css`.
4. **Full-stack fork:** `EurekaX\client\` duplicates `app/` + `frontend/` (`662 MB`).
