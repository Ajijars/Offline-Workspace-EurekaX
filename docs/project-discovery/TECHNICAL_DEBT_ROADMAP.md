# EurekaX — Technical Debt & Prioritized Roadmap

**Audit Date:** 2026-12-21  
Concrete remediation sequence ordered strictly by security risk, data integrity, and runtime breakage — before starting major new features or AEGIS integration.

---

## Phase 1 — P0 Critical Security, Integrity & Startup Fixes (Immediate)

1. **Fix `run.ps1` UTF-8 BOM** (verify `EF BB BF` + `0` PS 5.1 parse errors; add a CI/test check so future edits don't strip BOM) and fix `frontend/Dockerfile:31` (remove `COPY /app/public` or add `public/`).
2. **Eliminate critical backend security vulnerabilities:**
   - Fail closed on `execute_python` when Docker is unavailable (plus per-job container mount, `--user`, `--pids-limit`).
   - Partition `uploads/` & `workspace/` by `user_id`; remove direct `file_agent` access to `workspace/notebooks/`.
   - Block internal SQLite tables (`users`, `data_sources`, `query_history`, `audit_logs`, `revoked_tokens`, `permissions`, `security_alerts`) inside `sql_service.execute()`, block `ATTACH`/`PRAGMA`, default to read-only, switch `query_sanitizer`/`guardrails` to `role != "admin"`, and replace regex denylist with AST allowlist (`sqlglot`).
   - Stop logging MySQL provisioning SQL into `query_history` (fix `governance_router.py:236-238` + encrypt `DataSource.connection_config` with Fernet).
   - Scope `idempotency_middleware` cache key by `user_id` + query + body SHA-256 + TTL.
   - Scope LangGraph `thread_id` & WS `session_id` to `user_id` (and fix non-stream HITL paused response).
   - Authenticate/rate-limit `POST /api/auth/logout` (verify JWT before insert); fix `User.audit_logs` cascade so deleting a user never deletes `audit_logs`; revoke tokens on `change-password` and require `current_password` on `PUT /me`.
   - Enable `PRAGMA foreign_keys=ON` in `app/db/database.py` and honor `Settings.DATABASE_URL`.
3. **Environment & Repo Hygiene:**
   - Rebuild `EurekaX\venv` cleanly (eliminate `C:\SIH_Project\venv` refs), install `APScheduler==3.10.4`, decide on `watchdog`, declare missing deps in `requirements.txt`.
   - Triage staged `D  .env` and `113` dirty paths; add `secure_storage/` to `.gitignore`; verify no secrets exist in Git history (`git log`).
   - Retire/archive `client/`, `..\client_repo_temp\`, `scratch/` (incl. `test_endpoints.py` hardcoded creds), `sandbox/_agent_exec.py`, `app/static/` mount (remove Google Fonts CDN exposure), and reconcile/remove duplicate PII files in `uploads/` & `workspace/agent_files/`.

## Phase 2 — P1 Correctness, Data Safety & Streaming Hardening

4. **RAG & Streaming safety:** Fix `rag_service` to sanitize chunks *before* returning/yielding and preserve exact `[Source i]` indexes; add `guardrails.scan_output` to SSE/WS streams; fix `llm_service` `role="system"` injection & final thinking chunk bug; sanitize `compare_documents` & `/enrich`.
5. **Frontend critical bugfixes:** Fix `okf/page.tsx` `source_url` XSS (`http:`/`https:` allowlist), wheel zoom, drag-click, panel state, edge arrow, 12 empty catches; fix `WelcomeScreen` stale closure; fix `workspace` `addCell` unsaved-edit wipe; wire `/chat` message persistence + `history` `New Chat` ID; wire `stopStreaming` button; move `useEffect` data loads inside `<AuthGuard>` children on all 12 pages; fix `ChatHeader` GB unit & duplicate `#theme-toggle-btn`.
6. **Workflow & DB integrity:** Make `scheduler_service` fail loudly (or install `APScheduler`), remove fake/unsupported `notebook` schedule & `mongodb` cell acceptance (or implement them), clean up orphaned `.versions_{id}/` on notebook delete, fix `okf_service.enrich_with_ai` UUID bug, fix `enrich`/OKF `/stats` leak, fix `security_router` `/scan/*` to use POST body.

## Phase 3 — P2 Consolidation, Performance & Maintainability

7. **Consolidate duplicates:** Merge `database_router.py` & `query_router.py`; standardize API response envelopes & HTTP `201`/error codes; unify frontend fetch/refresh lock (`_refreshPromise`) & `generateSql` & `getModels()` store; define the 12 missing CSS variables & clean duplicate keyframes in `globals.css`; burn down remaining `57` ESLint warnings.
8. **Async & reliability:** Move sync `QdrantClient`, `embedding_service`, `document_service` extractors/OCR, and PyMongo calls to `asyncio.to_thread` / `AsyncQdrantClient`; add `threading.Lock` to lazy singletons; add `local_files_only=True`; fix dead `@retry` decorators; switch `MemorySaver` to `langgraph-checkpoint-sqlite`; remove or wire dead `planner_node` & `tool_registry.get_tool()` enforcement; fix `engine.dispose()` leaks & `httpx.AsyncClient` pooling; change `keep_alive=-1` to configurable idle timeout.
9. **Observability & Migrations:** Add Alembic migrations, retention/pruning jobs (`revoked_tokens`, `audit_logs`, `query_history`), and pass `ip_address` to `audit_service.log`.

## Phase 4 — P3 Feature Completion, Live E2E & AEGIS Integration

10. Start Ollama & Docker daemons; execute live E2E tests (chat, streaming, RAG citations, Vision OCR, multi-agent HITL, Docker Python sandbox); add Playwright UI E2E suite & CI checks (incl. PS 5.1 parse check & Dockerfile path check).
11. Complete missing UX features (`Ctrl+K` command palette, SQL syntax highlighting/pagination/saved-query CRUD, Ollama pull/evict UI, cross-encoder reranker, `security` policy CRUD, 5-role RBAC).
12. Once P0–P1 pass and AEGIS Phase 2 external benchmarks pass, integrate EurekaX → AEGIS via `sdk/aegis_client` HTTP PEP boundary (`127.0.0.1:9000`).
