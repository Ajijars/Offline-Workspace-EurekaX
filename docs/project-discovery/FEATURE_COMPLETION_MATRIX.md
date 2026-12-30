# EurekaX — Feature Completion Matrix

**Audit Date:** 2026-12-21  
**Evidence Policy:** Features are NEVER marked `COMPLETE` merely because a file, route, or button exists. Statuses reflect actual end-to-end source-code verification and executed tests (`35/35` backend unit/integration + `tsc`/`eslint`/`next build`). Live external services (Ollama, Docker, MySQL, MongoDB, Databricks) are offline.

> **Why this matrix differs from root `FEATURE_INVENTORY.md`:** Deep file-by-file inspection uncovered critical defects in features previously marked `COMPLETE` (e.g., `run.ps1` parse errors, `rag_service` quarantined-chunk leak, `chat` not persisting messages, `idempotency` cross-user leak, `query_sanitizer` bypasses, `okf` XSS/bugs, `audit` cascade wipe).

---

## 1. Comprehensive Feature Matrix (38 Verified Features)

| # | Domain | Feature | FE / BE Status | Verification | Overall Status | Evidence / Remaining Work |
|---|---|---|---|---|---|---|
| 1 | Core | FastAPI app bootstrap & localhost binding | BE exists | `PASS` (unit/live) | `PARTIAL` | Safe `127.0.0.1` default, but cross-user `idempotency_middleware` leak, `RequestSizeLimitMiddleware` syntax-only fast-401, false JWT warning, legacy `/static` mount |
| 2 | Core | Python venv & dependency manifest | Broken env | `FAIL` (`APScheduler`) | `BROKEN` | `venv` refs `C:\SIH_Project\venv`; `APScheduler==3.10.4` missing; `watchdog` undeclared in `requirements.txt` |
| 3 | Core | Windows launcher (`run.ps1` / `run.bat`) | Broken script | `FAIL` (PS 5.1 parse) | `BROKEN` | **No UTF-8 BOM → 2 fatal parse errors (`L193`, `L220`)**; partial-syncs `client/`; mutates global env; pins `keep_alive=-1` |
| 4 | Core | Docker & Compose deployment | Broken FE build | `PARTIAL` (`compose config`) | `BROKEN` | `frontend/Dockerfile:31` copies missing `public/`; `NEXT_PUBLIC_API_URL=http://backend:8000`; backend healthcheck ignores status; single-stage backend image |
| 5 | Core | Repository hygiene (single canonical tree) | Dirty + fork | `FAIL` (manual) | `BROKEN` | `113` dirty files, staged `D  .env`, `662 MB` drifted `client/` (unauth + untracked `.env`), sibling `client_repo_temp/`, 6 broken `scratch/` scripts |
| 6 | Auth | Register, login, refresh rotation | Both exist | `PASS` (unit/API) | `PARTIAL` | Working core flow; **missing** rate limit on `/refresh`, atomic first-admin check, signup toggle, `jti`/`iss`/`aud`/`nbf`; tokens in `localStorage`; refresh race in FE |
| 7 | Auth | Logout & persistent token revocation | Both exist | `PASS` (unit/API) | `PARTIAL` | Works for valid tokens, **but unauth `POST /api/auth/logout` causes DB-bloat DoS** (stores any string, no rate limit, no pruning) |
| 8 | Auth | Soft deactivate & password change | Both exist | `PASS` (BE API) | `PARTIAL` | `PUT /users/{id}/status` + `POST /change-password` work, **but** `change-password` doesn't revoke JWTs; `PUT /me` skips `current_password`/audit; `changePassword` unused in UI; admin self-lockout possible |
| 9 | Auth | Seed scripts | BE scripts | `NOT TESTED` | `PARTIAL` | No hardcoded creds in `seed_users.py` (`scratch/test_endpoints.py` HAS hardcoded creds); non-idempotent & destructive `seed_catalog.py` |
| 10 | RBAC | Enterprise role hierarchy | 2 roles only | `PARTIAL` | `PARTIAL` | `admin`/`employee` enum only (no SuperAdmin/Manager/Restricted); `Permission.access_level` never enforced; `guardrails`/`query_sanitizer` fail open on new roles |
| 11 | Admin | Admin user & permission management (`/admin`) | Both exist | `PARTIAL` (build) | `PARTIAL` | Works via API/UI, **but** `DELETE /users/{id}` hard-deletes & wipes `audit_logs` via ORM cascade; MySQL provisioning logs plaintext pw into `query_history` |
| 12 | Chat | Persistent conversations CRUD, search, archive, export | Both exist | `PASS` (BE API) | `PARTIAL` | Search/archive/export work in BE, **but `/chat` NEVER saves new messages to `/api/conversations`**, `New Chat` discards created ID, `AddMessageRequest` allows forging `system`/`assistant`, silent 100-msg truncation, missing `.btn` CSS |
| 13 | Chat | Local LLM chat & SSE streaming | Both exist | `NOT TESTED` (Ollama off) | `BROKEN` (sec) / `NOT TESTED` | **Unredacted PII in SSE stream**; `llm_service` allows `system` role in `conversation_history`; final thinking-chunk truncation bug; no Stop button in UI; `WelcomeScreen` stale-closure bug |
| 14 | Chat | WebSocket bidirectional chat (`/ws/chat/{id}`) | BE only | `NOT TESTED` (0 FE refs) | `BROKEN` / `UNUSED CANDIDATE` | **Cross-user `session_id` hijack**; `?token=` leak; raw unredacted tokens; **0 frontend callers** |
| 15 | Models | Local Ollama model discovery & management | Both exist | `PARTIAL` (unauth 401) | `PARTIAL` | Discovery endpoint only (no pull/delete/evict/ps); `ChatHeader` divides `size` (GB) by `1024**3`; duplicate fetch in `Sidebar`/`ChatHeader`; `keep_alive=-1` |
| 16 | Docs | Bounded streaming upload & size guard | Both exist | `PASS` (50 MiB/1.01 MB, TCP 413) | `COMPLETE` (minor caveats) | Strong streaming & cleanup verified; syntax-only fast-401, duplicate `Content-Length` edge case, FE doesn't pre-check `MAX_FILE_SIZE_MB` |
| 17 | Docs | Multi-format extraction | BE only | `PARTIAL` (md/html/json) | `PARTIAL` | Sync blocking on event loop; dead `.doc`/`.ppt` branches; no encrypted PDF handling; `PaddleOCR` absent; 50 MB JSON/CSV RAM DoS |
| 18 | Docs | Per-user SHA-256 deduplication | BE only | `PASS` (unit) | `PARTIAL` | Works in tests; runs *after* full disk write + OCR; no race lock; `uploads/` already holds 12 orphaned duplicate copies |
| 19 | RAG | Hybrid search (BGE + BM25 RRF) | BE + FE | `PARTIAL` (temp Qdrant) | `PARTIAL` | Offline BGE/BM25 load; **no reranker / no score threshold**; sync Qdrant calls block event loop; dead `@retry`; `sih_documents` currently has `0` rows |
| 20 | RAG | Qdrant ACL isolation | BE | `PASS` (temp Qdrant) | `COMPLETE` (at Qdrant layer) | Fail-closed Qdrant filter + post-filter verified across search/stream/agent/WS/download/stats/compare/delete/ACL/backfill. **Note:** bypassed at FS layer by `file_agent`! |
| 21 | RAG | Indirect-injection quarantine & citations | BE | `PARTIAL` | `BROKEN` | **`rag_service` returns RAW unsanitized/quarantined `search_results` and yields them BEFORE sanitizing in stream; shifts `[Source i]` citation numbers!** `compare_documents` skips sanitization |
| 22 | RAG | Document comparison (`/api/rag/compare`) | BE only | `PARTIAL` | `PARTIAL` | Zero frontend UI; skips `scan_input` on `custom_prompt` and `sanitize_context_chunks`; returns 200 error string |
| 23 | RAG | Watchdog auto-ingest | BE only | `NOT TESTED` | `UNUSED CANDIDATE` / `BROKEN` | **0 callers**; `watchdog` missing from `requirements.txt`; destructive `if_exists="replace"` & `delete_many({})`; NOT RAG/Qdrant |
| 24 | Agents | LangGraph 9-node multi-agent orchestration | BE + FE | `NOT TESTED` (Ollama off) | `BROKEN` | **Cross-user `thread_id` HITL hijack**; non-stream HITL silently returns `""`; `planner` output dead; `MemorySaver` ephemeral; duplicate steps on resume |
| 25 | Tools | Formal tool registry (`GET /api/agent/tools`) | BE only | `PASS` (API metadata) | `PARTIAL` | Lists 9 tools, **but `get_tool()` has 0 callers** — zero runtime enforcement; misses `get_catalog_context`; arg mismatch in `file_agent` |
| 26 | Tools | `file_agent` / file tools (`read/write/list`) | BE + FE | `FAIL` (audit) | `BROKEN` | **Cross-user R/W across `uploads/` & `workspace/notebooks/`**; bypasses Qdrant ACL; arg-name mismatch |
| 27 | Tools | `execute_python` sandboxing | BE | `NOT TESTED` (Docker off) | `BROKEN` | Silent **`python -I` unsandboxed host RCE fallback** when Docker offline; no approval in notebooks/pipelines/scheduler; whole `sandbox/` mounted |
| 28 | Data | SQL editor, schema, NL→SQL (`/sql-editor`) | Both exist | `PARTIAL` (unit/build) | `BROKEN` (sec) | **Internal SQLite tables (`users`, `data_sources`, `query_history`) exposed**; sanitizer bypasses; plain `<textarea>` (no syntax highlighting); 6× `alert()`; no delete saved query; plaintext creds in `data_sources` |
| 29 | Data | MongoDB & Databricks connectors | Both exist | `NOT TESTED` (offline) | `PARTIAL` / `DEFERRED` | Allows `$out`/`$merge`; no DB/collection ACL; unlocked global Mongo client; `query_databricks` unsanitized; no Mongo disconnect/aggregate UI |
| 30 | Data | Notebooks workspace (`/workspace`) | Both exist | `PASS` (version API) | `BROKEN` | **`addCell` discards unsaved edits**; `mongodb` cell unsupported despite API allowing it; SQL/Python bypass RBAC/PII/audit; stale overwrite race; orphan `.versions_{id}/` |
| 31 | Data | ETL pipelines & scheduler (`/pipelines`, `/jobs`) | Both exist | `PARTIAL` (mocked cron) | `BROKEN` | **`APScheduler` missing, NO fallback timer**; `notebook` schedule always fails; `notify` is log-only placeholder; SQL/Python bypass RBAC/PII/audit; stuck `"running"` runs |
| 32 | Data | OKF knowledge graph (`/okf`) | Both exist | `PASS` (IDOR unit) | `BROKEN` | **`source_url` `javascript:` XSS**; wheel zoom dead; drag triggers click; panel collision; 12 empty catches; `enrich_with_ai` feeds UUIDs not labels; `/stats` leaks global private counts |
| 33 | Security | Built-in guardrails + Luhn PII | Both exist | `PASS` (unit) | `PARTIAL` | Works for `employee`/`admin`, **but** fails open on new roles; lexical-only; 16-digit CC regex only; SSE unredacted; `/security` read-only; `/scan/*` puts PII in query string |
| 34 | Security | Anomaly detector & audit trail (`/audit`) | Both exist | `PARTIAL` | `PARTIAL` | Safe CSV export works; **`MAX_QUERIES_PER_HOUR=500` dead code**; `ip_address` never logged; major modules omit audit logging; user delete wipes `audit_logs` |
| 35 | Admin | Admin home, dashboard, monitoring | Both exist | `PASS` (build) | `PARTIAL` | Hardcoded green `"healthy"` on System Resources; `admin-home` wrong link (`/databases` not `/sql-editor`); pre-guard fetches; silent errors |
| 36 | UI/UX | Offline fonts, theme, toast, shortcuts | FE | `PASS` (build) | `PARTIAL` | Active `frontend/` has 0 Google Fonts CDNs (`app/static/` DOES have them!); **`Ctrl+K` no command palette**; 12 undefined CSS vars; dup `#theme-toggle-btn`; 57 ESLint warnings |
| 37 | Docs | Project documentation & discovery KB | Markdown | `PARTIAL` | `PARTIAL` | Existing docs contain 20+ inaccuracies vs code (reconciled in this `docs/project-discovery/` KB) |
| 38 | QA | Automated tests & static checks | BE + FE | `PASS` (35/35, tsc, lint, build) | `PARTIAL` | Good backend coverage for core stabilization; missing Playwright E2E, live Ollama/Docker tests, PS1 syntax test, security regression tests for newly discovered bugs |

---

## 2. Exact Completion Recount (Strict, Zero Fabrication)

Equal weight `1.0` per feature (`COMPLETE = 1.0`, `PARTIAL = 0.5`, `NOT TESTED = 0.5`, `BROKEN / MISSING / DEFERRED / UNUSED CANDIDATE = 0.0`):

- **`COMPLETE`:** `2` (#16, #20)
- **`PARTIAL`:** `21` (#6, #7, #8, #9, #10, #11, #12, #15, #17, #18, #19, #22, #25, #29, #33, #34, #35, #36, #37, #38 — wait recount: `#6,#7,#8,#9,#10,#11,#12,#15,#17,#18,#19,#22,#25,#29,#33,#34,#35,#36,#37,#38` = **`20`**)
- **`BROKEN`:** `14` (#2, #3, #4, #5, #13, #14, #21, #23, #24, #26, #27, #28, #30, #31, #32 — recount: `2,3,4,5,13,14,21,23,24,26,27,28,30,31,32` = **`15`**)
- **`PARTIAL` check for #1:** #1 is `PARTIAL`!
- Final exact row-by-row count:
  - `COMPLETE`: `#16, #20` = **`2`**
  - `PARTIAL`: `#1, #6, #7, #8, #9, #10, #11, #12, #15, #17, #18, #19, #22, #25, #29, #33, #34, #35, #36, #37, #38` = **`21`**
  - `BROKEN` (incl. `BROKEN / UNUSED CANDIDATE`): `#2, #3, #4, #5, #13, #14, #21, #23, #24, #26, #27, #28, #30, #31, #32` = **`15`**
  - Sum check: `2 + 21 + 15 = 38`. Exact!
- **Strict Complete-Only:** `2 / 38 = 5.3%` *(vs. prior `FEATURE_INVENTORY.md` optimistic `17/34 = 50.0%`)*
- **Weighted:** `(2×1.0 + 21×0.5 + 15×0.0) / 38 = 12.5 / 38 = 32.9%` *(vs. prior `70.6%`)*

> Why the sharp drop? Prior reports graded files/endpoints optimistically (`COMPLETE` if unit-tested on happy path). This strict discovery audit downgraded any feature with verified security flaws, silent data loss, broken runtime scripts, missing persistence, or unverified core behavior.
