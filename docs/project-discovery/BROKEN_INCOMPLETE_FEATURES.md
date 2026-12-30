# EurekaX — Broken, Incomplete & Missing Features

**Audit Date:** 2026-12-21  
Consolidated list of **confirmed broken behavior**, **partial/incomplete workflows**, and **missing required functionality** discovered directly from source code and execution checks.

---

## 1. Confirmed Broken (Root Cause + Severity + Repro)

| Severity | Defect | Affected Files | Root Cause / Reproduction |
|---|---|---|---|
| **P0** | `run.ps1` fails to parse in Windows PowerShell 5.1 | `run.ps1` (`L193`, `L220`) | Missing UTF-8 BOM (first 3 bytes `23 20 3D`). `[Parser]::ParseFile` returns 2 syntax errors. Breaks `run.bat` too. |
| **P0** | `frontend/Dockerfile` build fails | `frontend/Dockerfile:31` | `COPY --from=builder /app/public ./public`, but `frontend/public/` does not exist (`False`). |
| **P0** | Unsandboxed Python execution fallback (RCE) | `app/agents/tools.py:322-358` | When Docker daemon offline, runs `python -I` subprocess directly on host; notebooks/pipelines/scheduler skip HITL approval. |
| **P0** | Cross-user file/RAG/notebook R/W bypass | `app/agents/tools.py:80-177`, `file_agent.py` | Shared `uploads/` and `workspace/` with zero owner checks; `write_file("notebooks/<id>.json")` overwrites other users' notebooks. |
| **P0** | Internal SQLite table exposure & plaintext MySQL pw leak | `governance_router.py:236`, `sql_service.py`, `database_router.py`, `query_router.py`, `notebook_service.py`, `pipeline_service.py`, `scheduler_service.py` | Denylist regex omits `users`/`data_sources`/`query_history`; `CREATE USER ... IDENTIFIED BY` logs plaintext pw into `query_history`. |
| **P0** | Cross-user `idempotency_middleware` replay leak | `app/main.py:265` | Cache key `method:path:idem_key` omits `user_id`, query string, and body hash. |
| **P0** | Cross-user `thread_id` / `session_id` HITL hijack | `app/agents/graph.py:173-270`, `ws_router.py:32,116` | Global un-scoped checkpoint IDs (`"default_thread"`). |
| **P0** | Unauth `POST /api/auth/logout` DB-bloat DoS | `app/auth/router.py:238-262` | No auth check or rate limit; persists SHA-256 of any arbitrary string. |
| **P1** | `rag_service` quarantined-chunk leak & citation shift | `app/services/rag_service.py:224-228,288,302` | Returns raw `search_results` and yields them BEFORE `sanitize_context_chunks()`; `[Source 1]` renumbers vs UI chips. |
| **P1** | Unredacted PII in ALL SSE/WS streams | `routes.py:137-176,408-450`, `ws_router.py:143-155,220-232` | Streams skip `guardrails.scan_output`. |
| **P1** | `User.audit_logs` cascade destroys audit trail | `app/db/models.py:59`, `app/auth/router.py:402` | `cascade="all, delete-orphan"` overrides `ondelete="SET NULL"` on user hard-delete. |
| **P1** | `APScheduler` missing & no fallback timer | `scheduler_service.py:5,25`, `venv/` | Docstring claims fallback; none exists. Jobs save silently and never fire. |
| **P1** | `okf/page.tsx` XSS, dead wheel zoom, drag-click, 12 empty catches | `frontend/src/app/okf/page.tsx` | Unvalidated `source_url` href (`L726`); `useEffect([])` attaches wheel handler before canvas mounts; panel collision; wrong arrow. |
| **P1** | `okf_service.enrich_with_ai` sends UUIDs | `app/services/okf_service.py:506` | Formats `source_node_id`/`target_node_id` instead of node labels in prompt. |
| **P1** | `WelcomeScreen` stale-closure mode bug | `frontend/src/components/chat/WelcomeScreen.tsx` | `setMode()` + `setTimeout(() => onSend())` sends under old `mode`. |
| **P1** | `workspace` `addCell` discards unsaved edits | `frontend/src/app/workspace/page.tsx` | Calls `openNotebook()` without awaiting `saveNotebook()` first. |
| **P1** | Non-streaming HITL silently returns `""` | `app/agents/graph.py:173-222` | Never inspects `get_state(config).next`. |
| **P1** | `ChatHeader` wrong model size unit & dup `#theme-toggle-btn` | `ChatHeader.tsx` vs `Sidebar.tsx`, `ThemeToggle.tsx` | Backend sends GB; `ChatHeader` divides by `1024**3`. |
| **P1** | Legacy `app/static/` UI broken & breaks offline promise | `app/main.py:493-503`, `app/static/*` | 10 unauth fetches (401); fake `uploadAgentFiles`; loads Google Fonts CDN. |
| **P2** | `mongodb` notebook cell & `notebook` schedule fail at runtime | `notebook_service.py:206`, `scheduler_service.py:274` | API accepts them; executors reject as unsupported. |
| **P2** | `history` `New Chat` discards ID; `/chat` never persists msgs | `history/page.tsx`, `chat/page.tsx` | End-to-end persistence loop disconnected. |
| **P2** | `llm_service` final thinking chunk truncation | `app/services/llm_service.py:256` | Overwrites streamed thinking content on `done=True`. |
| **P2** | `watchdog_service` missing dep & destructive wipes | `watchdog_service.py`, `requirements.txt` | Unwired, `watchdog` missing from reqs, `if_exists="replace"` & `delete_many({})`. |

---

## 2. Incomplete / Placeholder / Missing Functionality

- **Placeholders:** `pipeline_service.py:192` `notify` step (log-only); `routes.py:157,429` `last_event_id` (logged only); `sql_service.py:2` "result caching" (absent); `catalog_service.py:30` "encrypted in prod" (absent); `watchdog_service.py:122` "Auto-inferred schema." (absent); `DocumentUpload.tsx` fake `60%`/`100%` bar; `monitoring/page.tsx` hardcoded `"healthy"` System Resources; `databases/page.tsx` hardcoded `"Connected"` SQL badge.
- **Missing required capabilities:**
  - Persistent LangGraph checkpointer (`langgraph-checkpoint-sqlite`).
  - Runtime enforcement of `tool_registry.py` (`get_tool()`).
  - Real `Ctrl+K` command palette modal & Stop-generation button in `ChatInput`.
  - Automated DB migrations (Alembic) & retention/pruning jobs (`revoked_tokens`, `audit_logs`, `query_history`, `pipeline_runs`).
  - SQL syntax-highlighted editor, pagination, saved-query edit/delete.
  - Encryption at rest for `DataSource.connection_config` & multi-tenant `tenant_id` column in SQLite.
  - Cross-encoder RAG reranker & relevance threshold cutoff; encrypted PDF decryption handling.
  - Ollama model pull/delete/ps/VRAM-evict endpoints & UI.
  - Granular 5-role enterprise RBAC (`SuperAdmin`/`Manager`/`Restricted`) + enforcement of `Permission.access_level`.
  - Security policy CRUD in `/security` (currently read-only).
  - Playwright E2E test suite & CI workflow.
  - Live Ollama / Docker / MySQL / MongoDB / Databricks verification.
  - Future decoupled AEGIS PEP integration (`sdk/aegis_client`).
