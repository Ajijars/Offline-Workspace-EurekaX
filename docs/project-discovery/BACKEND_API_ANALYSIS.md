# EurekaX — Backend & API Analysis (`103` HTTP + `1` WebSocket = `104` Routes)

**Audit Date:** 2026-12-21  
**Verified Against:** All 14 mounted routers in `app/main.py:477-490`, `app/auth/router.py`, `app/api/*.py`.  
**Auth Legend:** `None` = Public | `U` = `get_current_user` | `A` = `require_admin` | `WS` = `_authenticate_ws(?token=)`.

---

## 1. Router Summary Table

| Router File | Prefix | Routes | Frontend Callers | Primary Issues |
|---|---|---:|---|---|
| `app/auth/router.py` | `/api/auth` | 11 | Login, Register, Admin (8/11; `/me`, `/change-password`, `PUT /me` unused) | Unauth `/logout` DB-bloat DoS; no rate limit on `/refresh`/`/logout`/`/change-password`; password change skips revocation; `PUT /me` skips current pw; hard `DELETE` wipes `audit_logs` |
| `app/api/routes.py` | `/api`, `/api/rag`, `/api/agent` | 19 | Chat/RAG/Agent/Dashboard (11/19) | Unredacted SSE PII; unauth `/health` info disclosure; `compare` skips `scan_input`; cross-user `thread_id`/files; `str(e)` 500 leaks |
| `app/api/conversation_router.py` | `/api/conversations` | 9 | `/history`, `/chat?conv=` | `AddMessageRequest` allows `role="system"|"assistant"`; silent 100-msg truncation; inconsistent owner vs admin |
| `app/api/database_router.py` | `/api/db` | 10 | `/databases`, homes | Duplicates `query_router`; SSRF conn string; no Mongo RBAC/PII/audit; SQL denylist misses internal tables; unbounded `limit` |
| `app/api/governance_router.py` | `/api/governance` | 12 | `/governance`, `/admin`, `/audit`, homes | **Plaintext MySQL pw saved in `query_history` (`L236-238`)**; hardcoded `ON mysql.{table}`; `os.getenv`; swallows errors; un-audited catalog add |
| `app/api/jobs_router.py` | `/api/jobs` | 1 | `/jobs` | Trailing slash `/api/jobs/` (307 redirect); loads all users/items into RAM |
| `app/api/okf_router.py` | `/api/okf` | 16 | `/okf` (13/16) | `/stats` leaks global private counts; unsanitized `Content-Disposition`; `source_url` allows `javascript:`; unvalidated import; no `/enrich` guardrails |
| `app/api/pipeline_router.py` | `/api/pipelines` | 12 | `/pipelines`, `/sql-editor` | Accepts unsupported `notebook` schedule; `notify` mock; HTTP 200 on failed run; SQL/Python lack RBAC/audit/approval |
| `app/api/query_router.py` | `/api/query` | 10 | `/sql-editor`, `/databases` | Duplicates `database_router`; SQL denylist misses internal tables; SSRF in `/schema` before perm check; bare `except:` (`L245`) |
| `app/api/security_router.py` | `/api/security` | 5 | `/security` (3/5) | `/scan/input` & `/scan/output` put PII `text` in **query string**; `/policies` exposed to employees |
| `app/api/workspace_router.py` | `/api/workspace` | 9 | `/workspace` | Accepts unsupported `mongodb` cell; SQL/Python lack RBAC/audit/approval; `cells` untyped; shared FS exposed to `file_agent` |
| `app/api/ws_router.py` | *(none)* | 1 WS | **0 frontend callers** | Cross-user `session_id`/checkpoint hijack; `?token=` leak; raw unredacted tokens; no rate limit/audit |

---

## 2. Complete Route Inventory (104 Routes)

### Auth (`/api/auth` — 11)
`POST /register` (None, 5/m), `POST /login` (None, 10/m), `POST /refresh` (None), `POST /logout` (None — **DoS!**), `GET /me` (U), `PUT /me` (U — skips current_pw!), `POST /change-password` (U — skips revocation!), `GET /users` (A), `PUT /users/{user_id}/role` (A), `PUT /users/{user_id}/status` (A), `DELETE /users/{user_id}` (A — hard delete, wipes audit!).

### Core LLM, RAG & Agent (`/api`, `/api/rag`, `/api/agent` — 19)
`POST /api/chat` (U), `POST /api/chat/stream` (U — **no output PII scan**), `GET /api/health` (None — leaks URLs/paths/counts), `GET /api/models` (U), `POST /api/rag/upload` (U; non-private=A), `POST /api/rag/query` (U), `POST /api/rag/query/stream` (U — **no output PII scan + leaks raw chunks**), `POST /api/rag/compare` (U — no `scan_input`/chunk sanitize, 0 UI refs), `GET /api/rag/documents` (U), `GET /api/rag/documents/{doc_id}/download` (U — 0 UI refs, O(N) list scan), `DELETE /api/rag/documents/{doc_id}` (U), `PUT /api/rag/documents/{doc_id}/acl` (U/A — 0 UI refs), `POST /api/rag/admin/backfill-acl` (A — 0 UI refs), `GET /api/rag/stats` (U), `POST /api/agent/upload` (U — shared dir, misses `.bmp/.tiff/.gif`), `POST /api/agent/run` (U — silent empty on pause, un-scoped `thread_id`), `POST /api/agent/run/stream` (U — dup steps on resume), `GET /api/agent/status` (U), `GET /api/agent/tools` (U — metadata-only, 0 UI refs).

### Conversations (`/api/conversations` — 9)
`GET /stats` (U), `GET ""` (U), `POST ""` (U, 201), `GET /{conversation_id}` (U — 100-msg cap), `PUT /{conversation_id}` (U — owner-only), `DELETE /{conversation_id}` (U), `POST /{conversation_id}/archive` (U), `GET /{conversation_id}/export?fmt=json|markdown` (U), `POST /{conversation_id}/messages` (U — owner-only, role-forge bug).

### Database (`/api/db` — 10) & Query (`/api/query` — 10) *(heavily duplicated)*
- **`/api/db`:** `POST /mongodb/connect` (A, SSRF), `GET /mongodb/status` (U), `GET /mongodb/databases` (U), `GET /mongodb/collections` (U), `GET /mongodb/schema` (U), `POST /mongodb/query` (U), `POST /mongodb/aggregate` (U — **0 UI refs**), `POST /sql/execute` (U, conn_str=A), `GET /sql/history` (U — unbounded `limit`), `GET /status` (U).
- **`/api/query`:** `POST /sql` (U), `POST /generate-sql` (U), `GET /schema` (U — SSRF before perm check), `POST /mongodb` (U — **0 UI refs**), `GET /mongodb/databases` (U), `GET /mongodb/collections/{database}` (U), `GET /mongodb/schema/{database}/{collection}` (U), `GET /history` (U), `POST /save` (U, returns 200), `GET /saved` (U).

### Governance (`/api/governance` — 12)
`GET /sources` (U), `POST /sources` (A), `DELETE /sources/{source_id}` (A), `GET /catalog` (U), `POST /catalog` (A — un-audited), `GET /catalog/{entry_id}` (U), `GET /catalog/{entry_id}/lineage` (U), `GET /permissions/{user_id}` (A), `POST /permissions` (A — **plaintext MySQL pw leak!**), `DELETE /permissions/{perm_id}` (A), `GET /audit` (A), `GET /audit/summary` (A).

### Jobs (`/api/jobs` — 1), OKF (`/api/okf` — 16), Pipelines (`/api/pipelines` — 12), Security (`/api/security` — 5), Workspace (`/api/workspace` — 9), WS (`1`)
- `GET /api/jobs/` (U, trailing slash).
- `GET/POST /packages`, `GET/PUT/DELETE /packages/{id}`, `GET/POST /packages/{id}/nodes`, `PUT/DELETE /nodes/{id}`, `GET/POST /packages/{id}/edges`, `DELETE /edges/{id}`, `GET /packages/{id}/export`, `POST /import`, `POST /packages/{id}/enrich`, `GET /stats` (**global leak**).
- `GET/POST /api/pipelines`, `GET/PUT/DELETE /{id}`, `POST /{id}/run`, `GET /{id}/runs`, `GET /schedules/all`, `POST /schedules`, `PUT/DELETE /schedules/{job_id}`, `PUT /schedules/{job_id}/toggle`.
- `GET /api/security/policies` (U — exposes rules), `GET /alerts` (A), `PUT /alerts/{id}/resolve` (A), `POST /scan/input` (U — **0 UI refs**, query-param PII), `POST /scan/output` (U — **0 UI refs**, query-param PII).
- `GET/POST /api/workspace/notebooks`, `GET/PUT/DELETE /{id}`, `POST /{id}/cells`, `POST /{id}/cells/{cell_id}/run`, `GET /{id}/versions`, `POST /{id}/versions/{version_id}/restore`.
- `WS /ws/chat/{session_id}` (WS-JWT — **0 UI refs**).

---

## 3. Structural API Inconsistencies & Dead Route Candidates

- **Inconsistent response envelopes:** Mix of raw arrays (`jobs`, `query/history`, `query/saved`, `governance/catalog`, `pipelines`, `notebooks`), wrapped dicts (`conversations`, `db/sql/history`, `rag/documents`), `{"detail"}` vs `{"error":{code,message,request_id}}`, and HTTP 200 error dicts/strings (`rag/compare`, `pipelines/run` on failure, `mongodb/query`).
- **Inconsistent HTTP status codes:** Some creates return `201` (`auth/register`, `conversations`, `governance/sources`, `pipelines`, `notebooks`), others `200` (`okf/*`, `query/save`, `workspace/cells`).
- **Dead / unreferenced routes (0 UI/static/test hits):** `WS /ws/chat/{session_id}`, `POST /api/db/mongodb/aggregate`, `POST /api/query/mongodb`, `POST /api/security/scan/input`, `POST /api/security/scan/output`.
- **Unused backend-only-tested routes (no UI):** `/api/rag/compare`, `/api/rag/documents/{id}/download`, `/api/rag/documents/{id}/acl`, `/api/rag/admin/backfill-acl`, `/api/agent/tools`, `/api/auth/me`, `/api/auth/change-password`, `PUT /api/auth/me`.
- **Duplicate API surface:** `database_router` vs `query_router` (SQL execution, SQL history, MongoDB browse/query with diverging response shapes & security checks).
