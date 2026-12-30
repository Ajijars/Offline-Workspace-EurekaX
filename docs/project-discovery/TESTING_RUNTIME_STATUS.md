# EurekaX — Testing & Actual Runtime Status

**Audit Date:** 2026-12-21  
**Note:** During this read-only discovery phase, **no application files were edited** and tests were not re-run (results below cite exact executed logs from `task-357` and `task-400` in this same session, plus direct read-only checks executed during discovery).

---

## 1. Test Classification & Actual Execution Status

| Suite / Check | Classification | Command / Evidence | Status | Actual Output |
|---|---|---|---|---|
| `pip check` | Env / Dependency | `venv\Scripts\python.exe -m pip check` (`task-357`) | `PASS` | `No broken requirements found.` |
| `compileall` | Static Compile | `compileall -q app scripts tests` (`task-357`) | `PASS` | Exit `0` |
| `tests/test_production_checks.py` | Unit + Integration + ACL + Upload | `unittest` (`task-357`) | `PASS` | `27/27 OK` (part of `35 tests in 77.504s`; 2 harmless Starlette `ResourceWarning`s) |
| `tests/test_master_features.py` | Unit + API Integration | `unittest` (`task-357`) | `PASS` | `8/8 OK` (part of `35 tests in 77.504s`; `0` deprecation warnings) |
| Frontend TypeScript | Static Type Check | `npx tsc --noEmit` (`task-357`) | `PASS` | Exit `0` |
| Frontend ESLint | Static Lint | `npm run lint` + JSON (`task-357`, `task-400`) | `PASS` | `57 problems (0 errors, 57 warnings)` |
| Frontend Production Build | Build | `npm run build` (`task-357`) | `PASS` | Exit `0` — **`19` static routes** (`18` `page.tsx` + `/_not-found`; NOT `20`!) |
| DB / Qdrant Integrity | Database | Read-only `PRAGMA integrity_check` (discovery run) | `PASS` | `eurekax.db`: `ok` (18 tables); `chinook.sqlite`: `ok` (11 tables); `sih_documents/storage.sqlite`: `ok` (`0` rows) |
| `run.ps1` PS 5.1 Parse | Script Syntax | Direct `[Parser]::ParseFile` (discovery run) | **`FAIL`** | **2 parse errors** (`L193` missing Catch/Finally; `L220` unterminated string); first 3 bytes `23 20 3D` (no BOM!) |
| `APScheduler` Import | Dependency Runtime | Prior check | **`FAIL`** | `ModuleNotFoundError: No module named 'apscheduler'` |
| `frontend/Dockerfile` Build | Container Build | Direct `Test-Path frontend\public` = `False` | **`FAIL`** (guaranteed) | `COPY /app/public ./public` (`L31`) will fail |
| Live Ollama Chat / Stream / RAG / Agent / Vision E2E | Live AI E2E | Ollama daemon offline (`:11434`) | `BLOCKED` / `NOT TESTED` | Daemon not running |
| Docker Sandboxed `execute_python` | Security / Container | Docker daemon offline | `BLOCKED` / `NOT TESTED` | Falls back to un-isolated `python -I` |
| MySQL / MongoDB / Databricks Live | External DB Integration | Daemons offline / unconfigured | `BLOCKED` / `NOT TESTED` | Offline |
| Playwright / Browser E2E | Frontend E2E | No test suite exists | `NOT TESTED` | Zero browser automation |
| `scripts/*`, `app/static/*`, `watchdog_service` | Misc | Zero automated tests | `NOT TESTED` | Untested (`app/static` known broken by missing auth) |
| Performance / Load / Soak | Performance | Prior single-upload `50 MiB → 1.01 MB` RAM + live TCP `55 MiB → 413` only | `PARTIAL` | No multi-user load, RAG latency, or TTFT benchmark (Ollama offline) |

---

## 2. Critical Coverage Blind Spots in Existing `35` Tests

1. **`test_symlink_or_junction_escape_blocked` (`test_production_checks.py:691`)** silently skips its assertion if OS denies link creation (`if linked:`).
2. **No test** checks cross-user `idempotency_middleware` replay (`app/main.py:265`), unauth `POST /api/auth/logout` DB-bloat DoS, `PUT /api/auth/me` password change, JWT revocation after `change-password`, or `User` hard-delete audit-trail wipe.
3. **No test** exercises `query_sanitizer` bypasses (`UNION ALL`, `ATTACH`, `PRAGMA`, `DR/**/OP`, `$out`/`$merge`, unknown roles) or internal SQLite table blocking.
4. **No test** covers `file_agent` cross-user `uploads/`/`notebooks/` access, `thread_id` cross-user HITL hijack, or `rag_service` returning quarantined chunks / shifted `[Source i]` indexes.
5. **No test** checks `routes.py` SSE `/chat/stream` or `/rag/query/stream` output PII redaction (currently unredacted!).
6. **No test** parses `run.ps1` under PS 5.1, verifies `frontend/Dockerfile` paths, or checks `requirements.txt` import completeness (`watchdog`).
7. **Mocked boundaries:** `embed_texts`/`embed_sparse_texts`/`embed_query`/`ollama_service.generate*`/`sql_service.execute`/`pipeline_service.run`/`notebook_service.delete` are mocked in several tests; WS `_stream_rag` uses `_DummyWS` rather than real WebSocket transport.
