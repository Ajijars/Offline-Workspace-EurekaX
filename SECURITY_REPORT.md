# EurekaX — Security Report

> **Historical snapshot (2026-12-21):** Superseded by [`SECURITY_REMEDIATION_REPORT.md`](SECURITY_REMEDIATION_REPORT.md) (2026-12-22).

**Date:** 2026-12-21  
**Scope:** Canonical `app/` and `frontend/` (`C:\EurekaX_Offline_Workspace\EurekaX`).

## 1. Controls Implemented & Verified

| Control | Implementation | Verification |
|---|---|---|
| Auth & Persistent Revocation | `bcrypt`, `HS256` JWT, SHA-256 `RevokedToken` table, refresh rotation, `POST /logout`, `PUT /users/{id}/status`, `POST /change-password`, rate limiting | `test_auth_refresh_rotation_and_persistent_revocation`, `test_logout_revokes_access_and_refresh_tokens`, `test_auth_user_status_and_change_password` |
| Fail-Closed Qdrant ACL | `VectorService.build_acl_filter` + `is_payload_accessible` (missing `user_id` or `tenant_id` denied for non-admins); owner/shared/role enforced on search, stream, WS, agent, download, compare, delete, stats, ACL update | `test_real_local_qdrant_acl_lifecycle`, `test_acl_across_stream_agent_ws_download_stats_and_acl_update` |
| Per-User Dedup Isolation | `find_document_by_sha256` scoped strictly to `(owner_id, tenant_id)` | `test_new_document_extractors_and_per_user_sha256_dedup` |
| Upload DoS & Unauth Spool Defense | 1 MiB chunked streaming (`stream_upload_to_file`), incremental SHA-256, `RequestSizeLimitMiddleware` fast-`401` before multipart parsing + `Content-Length`/chunked `413`, single `http.response.start`, temp/failure cleanup | `test_upload_memory_safety`, `test_middleware_single_response_malformed_multipart_and_concurrent_uploads`, `test_unauthenticated_upload_fast_401_before_body_read`, live TCP `55 MiB → 413` |
| Localhost-Safe Binding | `APP_HOST=127.0.0.1` across `config.py`, `.env`, `.env.example`, `run.ps1`, `README.md`, `docker-compose.yml` (`EUREKAX_BIND_IP`) | Live `127.0.0.1:18082`, `127.0.0.1:13001`, `docker compose config` |
| Path Traversal & Symlink Defense | `_safe_path`, `_resolve_allowed_path`, `_validate_notebook_id`, `_validate_version_id`, filename sanitization | `test_safe_path_blocks_traversal_and_prefix_bypass`, `test_symlink_or_junction_escape_blocked`, `test_notebook_restore_version_validation_and_delete_404` |
| SQL / NoSQL / Scheduled Query Safety | `query_sanitizer` enforced on `/api/db/sql/execute`, notebooks, pipelines, **and scheduled queries at both creation and execution using creator's DB role (fail closed if inactive)** | `test_sql_blocks_injection_and_destructive_for_employee`, `test_scheduler_security_update_status_and_pipeline_delete_404` |
| Prompt Injection & PII Guardrails | NFKC, zero-width stripping, HTML comment inspection, nonce spotlighting, role-aware PII redaction with **Luhn credit-card validation** | `TestGuardrails`, `test_guardrails_luhn_credit_card_validation` |
| Safe CSV Export | RFC 4180 escaping, formula-injection neutralization, `URL.revokeObjectURL()` | Code verified in `audit/page.tsx`, `sql-editor/page.tsx`, `history/page.tsx` |
| Zero Hardcoded Seed Secrets | `scripts/seed_users.py` uses env vars or CSPRNG | Source verified |

## 2. Residual Risks & Open Security Items

1. **HIGH — Drifted unauthenticated `client/` directory:** Still exists on disk with stale v1 routes/guardrails. Recommend archiving/removing outside the workspace after confirming no LAN consumer depends on it.
2. **HIGH — Subprocess Python fallback:** `execute_python` uses Docker isolation Flags when Docker daemon runs, but falls back to `python -I` with stripped env when Docker is offline (not OS/VM isolated). Do not execute untrusted user code without Docker/gVisor.
3. **MEDIUM — Pre-existing staged `D  .env` in Git:** `.env` was previously tracked before being ignored. Review history and rotate any secret that was ever committed before pushing.
4. **MEDIUM — Lexical-only prompt injection defense:** Paraphrased/multilingual/visual indirect injections require future AEGIS Tier 1 ML integration via HTTP PEP.
5. **MEDIUM — No CSRF token (mitigated by Bearer header):** Auth uses `Authorization: Bearer` in JS, not cookies.
6. **LOW — Stale `venv` references (`C:\SIH_Project\venv`):** Rebuild cleanly to avoid invoking wrong-environment shims.
