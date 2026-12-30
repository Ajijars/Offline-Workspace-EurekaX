# EurekaX — File-by-File Inventory (Project-Owned Files)

**Audit Date:** 2026-12-21  
**Coverage:** `176` core non-client files (excl. `uploads/` & `qdrant_data/` blobs) + `client/` fork summary (`137` files). Every source file was read directly (`.env` values intentionally excluded).  
**Status Legend:** `COMPLETE` | `PARTIAL` | `BROKEN` | `MISSING` | `UNUSED CANDIDATE` | `DUPLICATED` | `OBSOLETE CANDIDATE` | `NOT TESTED` | `NEEDS INVESTIGATION`

---

## 1. Root Configs, Scripts & Documentation (21 files)

| Path | Bytes / Lines | Type | Purpose / Key Implementation | Status | Key Issues / Overlaps |
|---|---:|---|---|---|---|
| `.env` | 2,335 / — | Env | Local secrets (32 keys verified by name only; staged `D  .env` in Git!) | `NEEDS INVESTIGATION` | Secret values NOT read; staged deletion in Git |
| `.env.example` | 2,567 / 83 | Env template | Documents `OLLAMA_*`, `APP_*`, `QDRANT_*`, `EMBEDDING_*`, `JWT_*`, etc. | `PARTIAL` | `AGENT_TIMEOUT_SECONDS=120` vs `config.py` `600`; missing `CORS_ORIGINS`, `DATABASE_URL`, `EUREKAX_BIND_IP` |
| `.gitignore` | 540 / 60 | Git | Ignores `venv/`, `.env*`, `data/`, `qdrant_data/`, `uploads/`, `logs/`, `scratch/`, `sandbox/` | `PARTIAL` | Does NOT ignore `secure_storage/`; leftover `!client/frontend/.env.local.example` |
| `Dockerfile` | 1,279 / 45 | Docker | Single-stage `python:3.11-slim`, Tesseract, non-root `appuser`, `uvicorn --host 0.0.0.0` | `PARTIAL` | Single-stage (not multi-stage); copies `secure_storage/` into image; omits `watchdog` from `requirements.txt` |
| `docker-compose.yml` | 2,762 / 104 | Compose | 4 services (`backend`, `frontend`, `ollama`, `qdrant`), `EUREKAX_BIND_IP:-127.0.0.1` | `PARTIAL` | `NEXT_PUBLIC_API_URL=http://backend:8000` unreachable from browser; healthcheck ignores HTTP status; `:latest` tags |
| `requirements.txt` | 834 / 41 | Pip | 31 pinned packages (`fastapi`, `langgraph`, `qdrant-client`, `fastembed`, `APScheduler`, etc.) | `PARTIAL` | Missing `watchdog` (directly imported!) & `paddleocr`; `APScheduler==3.10.4` not installed in `venv` |
| `run.bat` | 131 / 5 | Batch | Wrapper calling `powershell -ExecutionPolicy Bypass -NoProfile -File "%~dp0run.ps1"` | `COMPLETE` | Blocked by broken `run.ps1` |
| `run.ps1` | 11,063 / 220 | PS1 | Windows launcher: GPU env vars, Ollama pin, kill ports, partial `client/` sync, backend/frontend start | **`BROKEN`** | **No UTF-8 BOM (`23 20 3D`) → 2 fatal PS 5.1 parse errors (`L193`, `L220`)!** Also mutates global env, pins `keep_alive=-1`, partial-syncs `client/` |
| `README.md` | 5,460 / 112 | Doc | Overview, stack, install, security summary | `PARTIAL` | Lists `langchain`/`langchain-ollama`/`PaddleOCR`, wrong `client/server_info.json` path |
| `ARCHITECTURE.md` | 4,035 / 42 | Doc | Prior architecture report | `PARTIAL` | Implies 18 ORM tables (17+1 orphan), 20 static routes (19 built / 18 pages), omits `/static` & 9 nodes |
| `DEPLOYMENT_GUIDE.md` | 2,117 / 29 | Doc | Local/Compose deployment notes | `PARTIAL` | Omits `watchdog`; treats sibling `client_repo_temp/` as inside repo; points to broken `run.ps1` |
| `DEVELOPER_GUIDE.md` | 1,991 / 51 | Doc | Dev commands | `PARTIAL` | Falsely claims `run.ps1` has UTF-8 BOM / 0 PS 5.1 errors |
| `FEATURE_INVENTORY.md` | 14,111 / 64 | Doc | 34-feature matrix (`70.6%` weighted) | `PARTIAL` | Stale `66` warnings; inline drafting typo `"18 — wait: 17"`; overstates `run.ps1`, `rag_service`, `watchdog` |
| `FINAL_PROJECT_REPORT.md` | 3,399 / 33 | Doc | Executive summary | `PARTIAL` | Stale `73.382s` / `66` warnings / `20/20` routes |
| `IMPLEMENTATION_ROADMAP.md` | 2,321 / 21 | Doc | Roadmap | `PARTIAL` | Repeats false `run.ps1` BOM & `20/20` route claims |
| `OFFLINE_COMPATIBILITY_REPORT.md` | 1,858 / 20 | Doc | Offline matrix | `PARTIAL` | Misses Google Fonts CDN in `app/static/index.html:10-12`; `PaddleOCR` absent |
| `PERFORMANCE_REPORT.md` | 2,095 / 24 | Doc | Measured RAM/upload/build | `PARTIAL` | Repeats `20/20` routes |
| `PROJECT_OVERVIEW.md` | 38,256 / 653 | Doc | Legacy presentation doc | `OBSOLETE CANDIDATE` | 12+ drifted claims (see `MASTER_PROJECT_KNOWLEDGE_BASE.md` §2) |
| `SECURITY_REPORT.md` | 4,058 / 28 | Doc | Prior security summary | `PARTIAL` | Misses critical findings (idempotency leak, `/logout` DoS, plaintext MySQL pw in `query_history`, `file_agent` ACL bypass, etc.) |
| `TESTING_REPORT.md` | 2,897 / 39 | Doc | Latest test run (`35/35`, `57` warn) | `PARTIAL` | Accurate `35/35` & `57` warn; still says `20/20` static routes (actual: 19 built / 18 `page.tsx`) |
| `verification_report.md` | 12,882 / 121 | Doc | P0 verification snapshot | `PARTIAL` | Falsely claims `run.ps1` BOM fixed; stale `~75` dirty count (actual: `113`); stale fast-401 note |

---

## 2. Backend Core, Auth, DB & Security (`app/` — 14 files)

| Path | Lines | Key Classes / Functions | Status | Concrete Notes |
|---|---:|---|---|---|
| `app/__init__.py` | 6 | `__version__ = "4.0.0"` | `COMPLETE` | Version marker |
| `app/config.py` | 99 | `Settings` (26 fields), `get_settings()` | `PARTIAL` | `DATABASE_URL` unused; `AGENT_TIMEOUT_SECONDS=600` vs `.env.example` `120`; no `load_dotenv()` for `os.getenv` callers |
| `app/main.py` | 536 | `lifespan`, `request_id_middleware`, `security_headers_middleware`, `idempotency_middleware`, `StreamingAwareGZipMiddleware`, `RequestSizeLimitMiddleware` | `PARTIAL` | **Cross-user idempotency cache key leak (`L265`)**; false JWT warning (`L151`); fast-401 syntax-only; mounts legacy `/static`; no CSP/HSTS |
| `app/rate_limit.py` | 10 | `limiter = Limiter(get_remote_address)` | `COMPLETE` | In-memory single-worker only |
| `app/auth/__init__.py` | 1 | Docstring | `COMPLETE` | Package marker |
| `app/auth/router.py` | 406 | 11 `/api/auth/*` endpoints | `PARTIAL` | **Unauth `/logout` DB-bloat DoS (`L238-262`)**; password change skips revocation; `PUT /me` skips current_pw; no `ip_address`; `DELETE` hard-deletes |
| `app/auth/security.py` | 231 | `RevokedToken`, JWT/bcrypt helpers, `get_current_user`, `require_admin`, unused `get_optional_user` & `require_employee_or_above` | `PARTIAL` | Missing `jti`/`iss`/`aud`/`nbf`; no pruning of `revoked_tokens`; inserts invalid strings on logout |
| `app/db/__init__.py` | 1 | Docstring | `COMPLETE` | Package marker |
| `app/db/database.py` | 75 | `engine`, `async_session`, `Base`, `init_db`, `get_db` | `PARTIAL` | Ignores `settings.DATABASE_URL`; **missing `PRAGMA foreign_keys=ON`** |
| `app/db/models.py` | 104 | `User`, `Permission`, `AuditLog` | `COMPLETE` | **`User.audit_logs` `cascade="all, delete-orphan"` (`L59`) wipes audit trail on user delete** |
| `app/security/__init__.py` | 1 | Docstring | `COMPLETE` | Package marker |
| `app/security/anomaly_detector.py` | 133 | `SecurityAlert`, `AnomalyDetector` | `PARTIAL` | `MAX_QUERIES_PER_HOUR=500` & `query_count_1h` **dead code**; unbounded `_rate_limits` dict |
| `app/security/guardrails.py` | 327 | `Guardrails`, `_luhn_valid`, `PII_PATTERNS` (7), `INJECTION_PATTERNS` (9) | `PARTIAL` | **Fail-open `role=="employee"` (`L169`)**; CC regex 16-digit only; `ip_address`/`phone_us`/`api_key` FP/FN gaps |
| `app/security/query_sanitizer.py` | 118 | `QuerySanitizer`, SQL/Mongo regexes | `PARTIAL` | **Fail-open `role=="employee"` (`L80,100`)**; multiple SQL/Mongo bypasses (`UNION ALL`, `ATTACH`, `PRAGMA`, `DR/**/OP`, `$out`, `$merge`, etc.) |

---

## 3. Backend Agents (`app/agents/` — 14 files)

| Path | Lines | Key Symbols | Status | Concrete Notes |
|---|---:|---|---|---|
| `app/agents/__init__.py` | 4 | `run_agent_workflow`, `agent_graph` | `PARTIAL` | Omits `stream_agent_workflow` export |
| `app/agents/state.py` | 39 | `AgentState` TypedDict | `PARTIAL` | `messages`, `plan`, `error` dead/unused downstream |
| `app/agents/catalog_tool.py` | 64 | `get_catalog_context`, `execute_catalog_query` | `BROKEN` | Leaks ALL schemas; zero dataset RBAC/audit/PII scan; unregistered `get_catalog_context` |
| `app/agents/code_agent.py` | 130 | `code_agent_node` | `PARTIAL` | Unsandboxed fallback RCE; hides `sandbox` type & `error`; no stdout injection scan or audit |
| `app/agents/data_agent.py` | 260 | `data_agent_node`, `_run_databricks` | `BROKEN` | Catalog SQL RBAC bypass; un-sanitized Databricks/CSV rows; `json.dumps` lacks `default=str` |
| `app/agents/file_agent.py` | 187 | `file_agent_node`, `_FILE_TOOLS` | `BROKEN` | **Cross-user R/W across `uploads/` & `workspace/notebooks/`**; arg mismatch (`path` vs `file_path`/`directory`) |
| `app/agents/general_agent.py` | 55 | `general_agent_node` | `PARTIAL` | Ignores `messages`/`plan`; no timeout/cancellation |
| `app/agents/graph.py` | 286 | `agent_graph` (9 nodes), `run_agent_workflow`, `stream_agent_workflow` | `BROKEN` | **Cross-user `thread_id` hijack**; `MemorySaver` ephemeral; non-stream HITL silently returns `""`; duplicate steps on resume |
| `app/agents/planner.py` | 79 | `planner_node` | `UNUSED CANDIDATE` | Output `state["plan"]` never read by any agent (wasted LLM call!) |
| `app/agents/rag_agent.py` | 115 | `rag_agent_node` | `PARTIAL` | Omits `tenant_id`; ignores `search_result["success"]`; no context cap |
| `app/agents/supervisor.py` | 127 | `supervisor_node`, `route_to_agent` | `PARTIAL` | Ignores `images` in `file_hints`; fragile non-greedy regex `\{.*?\}` |
| `app/agents/tool_registry.py` | 289 | `ToolSpec`, `TOOL_REGISTRY` (9 tools), `get_tool`, `list_tools` | `PARTIAL` | **Declarative only** (`get_tool` has 0 callers; permissions/audit/timeouts/approvals never enforced) |
| `app/agents/tools.py` | 507 | 8 tool funcs + `_safe_path` + `_resolve_allowed_path` | `BROKEN` | `python -I` RCE fallback; whole `sandbox/` mounted; cross-user FS access; hardcoded `"uploads"`; `PaddleOCR` re-init every call; sync blocking |
| `app/agents/vision_agent.py` | 147 | `vision_agent_node` | `PARTIAL` | Unchecked image payload; no OCR injection scan; `.bmp/.tiff/.gif` mismatch vs `routes.py` |

---

## 4. Backend API Routers (`app/api/` — 13 files)

| Path | Lines | Routes | Status | Key Notes |
|---|---:|---:|---|---|
| `app/api/__init__.py` | 1 | 0 | `COMPLETE` | Docstring stub |
| `app/api/conversation_router.py` | 259 | 9 | `PARTIAL` | Truncates msgs at 100; `AddMessageRequest` allows forging `system`/`assistant`; inconsistent admin override |
| `app/api/database_router.py` | 315 | 10 | `DUPLICATED` / `BROKEN` | Duplicates `query_router`; SSRF via custom conn string; no Mongo RBAC/PII/audit; SQL denylist misses internal tables; unbounded `limit` |
| `app/api/governance_router.py` | 306 | 12 | `BROKEN` | **Plaintext MySQL pw logged in `query_history` (`L236-238`)**; hardcodes `ON mysql.{table}`; `os.getenv`; swallows errors; un-audited catalog add |
| `app/api/jobs_router.py` | 70 | 1 | `PARTIAL` | Trailing slash `/api/jobs/`; loads all users/items into RAM |
| `app/api/okf_router.py` | 397 | 16 | `PARTIAL` | `/stats` leaks global private counts; unsanitized `Content-Disposition`; `source_url` allows `javascript:`; unvalidated import; no `/enrich` guardrails |
| `app/api/pipeline_router.py` | 202 | 12 | `PARTIAL` | Accepts unsupported `job_type="notebook"`; `notify` mock; returns 200 on failed run; SQL/Python lack RBAC/audit/approval |
| `app/api/query_router.py` | 359 | 10 | `DUPLICATED` / `PARTIAL` | Duplicates `database_router`; SQL denylist misses internal tables; SSRF in `/schema` before perm check; bare `except:` (`L245`) |
| `app/api/routes.py` | 810 | 19 | `PARTIAL` | **Unredacted PII on SSE streams**; unauth `/health` info disclosure; `compare` skips `scan_input`; cross-user `thread_id`/files; `str(e)` in 500s |
| `app/api/schemas.py` | 333 | — | `PARTIAL` | `HealthResponse` unused; unbounded `images`; missing `paused`/`pending_node` on `AgentResponse` |
| `app/api/security_router.py` | 78 | 5 | `PARTIAL` | `/scan/input` & `/scan/output` put PII `text` in **query string**; `/policies` exposed to employees |
| `app/api/workspace_router.py` | 120 | 9 | `PARTIAL` | Accepts unsupported `mongodb` cell; SQL/Python lack RBAC/audit/approval; `cells` untyped |
| `app/api/ws_router.py` | 358 | 1 WS | `BROKEN` / `UNUSED CANDIDATE` | Cross-user `session_id`/checkpoint hijack; `?token=` leak; unredacted streamed tokens; **0 frontend callers** |

---

## 5. Backend Services (`app/services/` — 17 files, `5,012` lines)

| Path | Lines | Status | Key Notes |
|---|---:|---|---|
| `app/services/__init__.py` | 1 | `COMPLETE` | Outdated docstring |
| `app/services/audit_service.py` | 115 | `COMPLETE` | Commits caller txn; `ip_address` never passed; no append-only guard |
| `app/services/catalog_service.py` | 171 | `PARTIAL` | Plaintext `connection_config`; `get_source` & `update_lineage` unused; unescaped `ilike`; missing FK cascade |
| `app/services/conversation_service.py` | 273 | `COMPLETE` | Non-atomic `message_count`; orphan messages if FK off; 100-msg silent truncation |
| `app/services/databricks_service.py` | 124 | `NOT TESTED` | No sanitizer/RO default; raw `str(e)`; off-by-one `truncated` |
| `app/services/document_service.py` | 486 | `PARTIAL` | Sync I/O + 300-DPI OCR on event loop; dead `.doc`/`.ppt` branches; no `is_encrypted`; 50 MB JSON/CSV RAM risk |
| `app/services/embedding_service.py` | 179 | `PARTIAL` | Unlocked singletons; sync calls in `async def`; missing `local_files_only=True` |
| `app/services/llm_service.py` | 346 | `NOT TESTED` | **`system` role injection via `conversation_history` (`L326`)**; `keep_alive=-1`; new `AsyncClient` per call; final thinking chunk bug (`L256`) |
| `app/services/mongodb_service.py` | 159 | `PARTIAL` | Allows `$out`/`$merge`; no DB/coll ACL; unlocked global `_client`; sync calls in `async def` |
| `app/services/notebook_service.py` | 288 | `PARTIAL` | Missing `mongodb` exec; SQL bypasses RBAC/PII/audit; stale overwrite race in `run_cell`; orphan `.versions_{id}/` |
| `app/services/okf_service.py` | 575 | `PARTIAL` | **`enrich_with_ai` sends UUIDs instead of labels (`L506`)**; global `/stats` leak; N+1 queries; non-atomic import; dup `_utcnow`/`_uuid` |
| `app/services/pipeline_service.py` | 231 | `PARTIAL` | `notify` log-only placeholder; no Mongo/transform; SQL bypasses RBAC/PII/audit; orphan runs; stuck `"running"` |
| `app/services/rag_service.py` | 508 | `PARTIAL` | **Returns raw quarantined `search_results` & shifts `[Source i]` citations!** Flattened history; un-sanitized `compare_documents`; dedup after OCR |
| `app/services/scheduler_service.py` | 310 | `BROKEN` | **No fallback timer** despite docstring; `APScheduler` absent from `venv`; `notebook` job fails; `toggle_job` broken; no perm re-check |
| `app/services/sql_service.py` | 307 | `PARTIAL` | No caching (docstring lie); RW default; internal tables exposed; CSV double-load + `ATTACH` bypass; `engine.dispose()` leak; bare `except:` (`L77`) |
| `app/services/vector_service.py` | 784 | `PARTIAL` | All 13 `async def` block event loop; dead `@retry`; silent Docker→local split-brain; deprecated `.search()`; tenant fallback mismatch (`L543`) |
| `app/services/watchdog_service.py` | 155 | `UNUSED CANDIDATE` / `BROKEN` | **0 callers**; `watchdog` missing from `requirements.txt`; destructive `if_exists="replace"` & `delete_many({})`; cross-thread set race |

---

## 6. Legacy Static UI (`app/static/`), Scripts, Sandbox, Scratch & Tests

| Path | Lines | Status | Key Notes |
|---|---:|---|---|
| `app/static/index.html` | 290 | `DUPLICATED` / `OBSOLETE CANDIDATE` | Loads Google Fonts CDN (`L10-12`); `v3.0.0`; mounted at `/` |
| `app/static/css/styles.css` | 1,268 | `DUPLICATED` / `OBSOLETE CANDIDATE` | Dark stylesheet for legacy UI |
| `app/static/js/app.js` | 1,023 | `BROKEN` / `OBSOLETE CANDIDATE` | 10 unauth fetches (401); `uploadAgentFiles` discards `FormData`; duplicate DOM IDs |
| `scripts/add_mysql_source.py` | 31 | `PARTIAL` | Non-idempotent; doesn't load `.env` |
| `scripts/download_datasets.py` | 38 | `PARTIAL` | Requires internet; no checksum; path mismatch |
| `scripts/seed_catalog.py` | 97 | `PARTIAL` | Destructive delete of all `DataSource` rows; missing dirs |
| `scripts/seed_secure_storage.py` | 87 | `PARTIAL` | Non-idempotent; leaves schema/row_count null |
| `scripts/seed_users.py` | 127 | `PARTIAL` | No hardcoded creds (good); refs non-existent tables |
| `scripts/setup_ollama.ps1` | 113 | `PARTIAL` | Mutates persistent User env vars; omits `qwen2.5vl:7b`; omits `--host 127.0.0.1` |
| `sandbox/_agent_exec.py` | 1 | `OBSOLETE CANDIDATE` | `print('hello world')` leftover |
| `scratch/test_agent.py`, `test_agent2.py`, `test_endpoints.py`, `test_pipeline.py`, `test_pipeline_auth.py`, `test_pipeline_direct.py` | 19–71 | `BROKEN` / `OBSOLETE CANDIDATE` | All 6 broken/unauth; 3 tracked in Git; **`test_endpoints.py:25,31` has `admin123`/`employee123`**; `test_pipeline_auth.py` uses nonexistent ORM kwargs |
| `tests/test_master_features.py` | 867 | `COMPLETE` (8 tests) | All passing; mocks embed/LLM/APScheduler |
| `tests/test_production_checks.py` | 997 | `COMPLETE` (27 tests) | All passing; symlink test silently skips if OS denies; misses live Ollama, Docker, cross-user idempotency, sanitizer bypasses |

---

## 7. Active Frontend (`frontend/` — 65 files; `src/` = 53 files)

Full page/component/hook/lib/store table with API URLs & line-level defects is in [FRONTEND_ANALYSIS.md](FRONTEND_ANALYSIS.md). Summary:
- **10 configs/docs + 2 lock/build files:** `package.json`, `package-lock.json`, `next.config.ts`, `tsconfig.json`, `tsconfig.tsbuildinfo`, `eslint.config.mjs`, `Dockerfile` (**BROKEN** — `COPY /app/public`), `.gitignore`, `AGENTS.md`, `CLAUDE.md`, `README.md`, `next-env.d.ts`.
- **20 `src/app/` files:** `layout.tsx`, `globals.css` (4,036 L, 12 undefined CSS vars), 18 `page.tsx` routes (`okf/page.tsx` `BROKEN` XSS/zoom/12 empty catches; remaining 17 `PARTIAL`).
- **19 `src/components/` files:** `TypingIndicator.tsx` (`UNUSED CANDIDATE`), `WelcomeScreen.tsx` (`BROKEN` stale closure), `ChatHeader.tsx` & `Sidebar.tsx` (`DUPLICATED` model fetch/size-unit conflict), others `PARTIAL`/`COMPLETE`.
- **5 `src/hooks/`, 6 `src/lib/`, 3 `src/stores/`:** All active; `csv.ts`/`constants.ts`/`useHealth.ts`/`appStore.ts` solid, others `PARTIAL` (unused exports, refresh race, `localStorage` tokens, `Ctrl+K` stub).

---

## 8. `client/` Fork Summary (`137` files, `662.24 MB` — `OBSOLETE CANDIDATE`)

- `client/app/` vs `app/`: `20` identical, `40` diverged, `0` unique to `client/`, `1` only in active (`tool_registry.py`); `4` stray `.pyc` files outside `__pycache__/`.
- `client/frontend/src/` vs `frontend/src/`: `17` identical, `33` diverged, `0` unique to `client/` (`aws/` dir is empty), `3` only in active (`AgentPanel.tsx`, `RAGPanel.tsx`, `csv.ts`).
- Unique deployment assets: `client/README.md`, `client/nginx/nginx.conf`, `client/certs/README_CERTS.md`, `client/config/server_info.json`, `client/scripts/{setup,start_client,test_connection,trust_cert}.ps1`, `client/frontend/.env.local.example`.
- Untracked local env files (values NOT read): `client/config/.env` (NOT covered by `client/.gitignore`!), `client/config/.env.client`, `client/frontend/.env.local`.
- **Severe regressions:** `0/16` auth deps on `client/app/api/routes.py`, `0/1` on `ws_router.py`, no RAG ACLs, weak guardrails, in-memory revocation set, `APP_HOST=0.0.0.0`, `QDRANT_COLLECTION_NAME=eurekax_documents`, prefix-bypass in `tools.py`, `GRANT SELECT` bug in `governance_router.py`.
