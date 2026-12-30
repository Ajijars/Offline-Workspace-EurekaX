# EurekaX — Testing Report

> **Historical snapshot (2026-12-21):** Superseded by [`TESTING_RESULTS.md`](TESTING_RESULTS.md) (2026-12-22).

**Date:** 2026-12-21  
**Suite Status:** **`35/35` Backend Tests `OK` (`77.504s`, `0` deprecation warnings) | Frontend `tsc 0`, `eslint 0 err / 57 warn`, `next build 20/20`**

## 1. Automated Backend Suites

Command:
```powershell
.\venv\Scripts\python.exe -m pip check
.\venv\Scripts\python.exe -m compileall -q app scripts tests
.\venv\Scripts\python.exe -m unittest tests/test_production_checks.py tests/test_master_features.py -v
```
- **`tests/test_production_checks.py` (`27/27 OK`):** Auth refresh rotation, logout revocation, RBAC, OKF IDOR, SQL/Mongo sanitizer, chat guardrails/PII, idempotency, path/symlink/notebook traversal, real local Qdrant ACL lifecycle across search/stream/agent/WS/download/stats/compare/delete/ACL-update/backfill, upload streaming below/exact/+1B/50 MiB, interrupted stream, malformed multipart `400`/`422`, concurrent `5×200 + 3×413`, single `http.response.start`, RAG failure cleanup, config defaults.
- **`tests/test_master_features.py` (`8/8 OK`):**
  1. `test_auth_user_status_and_change_password`
  2. `test_conversations_search_archive_restore_and_export` (cross-user isolated + LIKE wildcard escaping)
  3. `test_guardrails_luhn_credit_card_validation`
  4. `test_new_document_extractors_and_per_user_sha256_dedup` (`.md`, `.html`, `.json`, cross-user dedup isolation)
  5. `test_notebook_restore_version_validation_and_delete_404`
  6. `test_scheduler_security_update_status_and_pipeline_delete_404`
  7. `test_tool_registry_and_endpoint` (all 9 tools)
  8. `test_unauthenticated_upload_fast_401_before_body_read`

## 2. Frontend Checks

- `npx tsc --noEmit` → exit `0`
- `npm run lint` → exit `0` (`0` errors, `57` warnings — down from `79 → 74 → 66 → 57`, zero rules suppressed; `17` `no-explicit-any`, `15` `set-state-in-effect`, `11` `no-unused-vars`, `8` `immutability`, `2` `no-location-assign-relative-destination`, `2` `exhaustive-deps`, `1` `purity`, `1` `no-img-element`)
- `npm run build` → exit `0` (`20/20` static routes, `.next/standalone/server.js`)

## 3. Live Service & Integrity Checks

- `.\venv\Scripts\python.exe -m pip check` → `No broken requirements found.`
- `python -c "import apscheduler"` → `FAIL` (`ModuleNotFoundError`)
- Live default `uvicorn app.main:app --port 18082` → bound `127.0.0.1:18082`; `55 MiB` chunked TCP multipart → `413` (`0` ASGI errors, `/api/health` immediately `200`).
- Live `next dev -H 127.0.0.1 -p 13001` → bound `127.0.0.1:13001`.
- `docker compose config` → all 5 host ports bound to `127.0.0.1`.
- `PRAGMA integrity_check` → `data/eurekax.db`: `ok` (`18` tables); `qdrant_data/collection/sih_documents/storage.sqlite`: `ok` (`0` rows). SHA-256 hashes unchanged across full suite.
- **Not Tested (External Daemon Offline):** Live Ollama generation/streaming/vision/agent E2E, Playwright browser E2E, external MySQL/MongoDB/Databricks.
