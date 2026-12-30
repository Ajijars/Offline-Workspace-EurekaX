# EurekaX — Security Audit (Evidence-Based, Zero Secret Values)

**Audit Date:** 2026-12-21  
**Note:** No secret values from `.env`, `client/config/.env`, `client/config/.env.client`, or `client/frontend/.env.local` were read or included.

---

## 1. Critical Findings (Exploitable / Severe Impact)

| ID | Location | Vulnerability & Evidence | Impact | Recommended Fix |
|---|---|---|---|---|
| **SEC-C1** | `app/agents/tools.py:322-358`, `notebook_service.py:179`, `pipeline_service.py:183`, `scheduler_service.py` | **Unsandboxed Python RCE fallback:** When Docker is offline, `execute_python` runs `subprocess.run([sys.executable, "-I", ...])` with stripped env only — zero FS/network/CPU/RAM isolation. Notebooks, pipelines, and schedules bypass HITL approval. Even with Docker, `-v {abs_sandbox}:/sandbox:ro` leaks all concurrent scripts. | Arbitrary host command/file access & secret exfiltration | Fail closed when Docker unavailable (or isolate via per-job container + `--user`, `--pids-limit`, tmpfs); require approval/flag |
| **SEC-C2** | `app/agents/tools.py:80-177,206,395`, `file_agent.py:122-158`, `data_agent.py`, `vision_agent.py`, `routes.py:71-82`, `ws_router.py:265-271` | **Cross-user file / RAG ACL bypass & notebook tampering:** Any authenticated user can `list_files("uploads")`, `read_file("uploads/<other_user_doc>")` (bypasses Qdrant ACL!), and `write_file("notebooks/<other_id>.json", ...)` (tamper/indirect RCE). | Full cross-user confidential document theft & code injection | Partition `uploads/` and `workspace/` by `user_id`; track owner in DB; deny raw `notebooks/` writes |
| **SEC-C3** | `app/api/database_router.py:229-247`, `query_router.py:73-93`, `catalog_tool.py:36-64`, `notebook_service.py:183-199`, `pipeline_service.py:165-177`, `scheduler_service.py:254-273`, `sql_service.py:127,151` | **SQL dataset RBAC bypass & internal table exposure:** `notebook`/`pipeline`/`scheduler`/`catalog_tool` perform NO `catalog_entry` `Permission` check. Routers use denylist regex `\b{table}\b` on catalog tables only — internal tables (`users`, `data_sources` w/ plaintext creds, `query_history` w/ plaintext MySQL pw, `audit_logs`, `revoked_tokens`) remain queryable. `ATTACH DATABASE 'data/eurekax.db'` bypasses CSV `:memory:` SQLite. | Full DB dump & credential theft by any employee | Enforce strict allowlist against permitted tables, block internal tables inside `sql_service`, open RO connections by default |
| **SEC-C4** | `app/api/governance_router.py:236-238,277-278`, `app/services/catalog_service.py:30` | **Plaintext password persistence:** `grant_permission` passes `CREATE USER ... IDENTIFIED BY '{mysql_pw}';` to `sql_service.execute()`, logging plaintext MySQL password into SQLite `query_history.query_text`. `DataSource.connection_config` stores raw JSON creds. | Credential compromise via DB/query-history read | Use parameterized/non-logged MySQL provisioning; encrypt `connection_config` (Fernet/OS keychain) |
| **SEC-C5** | `app/agents/graph.py:173-270`, `routes.py:706,753`, `ws_router.py:32,116,277,322` | **Cross-user HITL checkpoint hijack (IDOR):** Un-scoped `thread_id` (default `"default_thread"`) and WS `session_id` allow User B to resume User A's paused `file_agent`/`code_agent` checkpoint (executing with User A's `metadata`). | Cross-user privilege/action hijacking | Prefix/bind `thread_id` & `session_id` to `user.id` and verify owner before resume |

---

## 2. High Findings

| ID | Location | Vulnerability & Evidence | Fix |
|---|---|---|---|
| **SEC-H1** | `app/main.py:265` | **Cross-user `idempotency_middleware` replay leak:** `cache_key` omits `user_id`, query string, and body hash. User B gets User A's cached response! | Include `user_id` (or auth hash), query string, body SHA-256, and TTL |
| **SEC-H2** | `app/auth/router.py:238-262`, `app/auth/security.py:62-78` | **Unauthenticated `POST /api/auth/logout` DB-bloat DoS:** Stores SHA-256 of any arbitrary string with zero auth/rate limit/pruning. | Verify JWT signature before insert; rate-limit; prune expired rows |
| **SEC-H3** | `app/security/query_sanitizer.py:50-100`, `app/security/guardrails.py:169` | **Fail-open roles & sanitizer bypasses:** Both check `if role == "employee":` (new roles skip redaction/filtering!). SQL misses `UNION ALL`, `UPDATE db.tbl SET`, `DR/**/OP`, `OR 1=1`, `ATTACH`, `PRAGMA`, `REPLACE`, `INTO OUTFILE`. Mongo misses `insert*`, `update*`, `deleteOne`, `$out`, `$merge`, `bulkWrite`. | Flip to `role != "admin"`; parse SQL via AST (`sqlglot`); allowlist Mongo read operators |
| **SEC-H4** | `app/api/routes.py:137-176,408-450`, `ws_router.py:143-155,220-232`, `rag_service.py:224-228,288,302` | **Unredacted PII in ALL streams & quarantined-chunk leak:** `/chat/stream`, `/rag/query/stream`, and WS raw tokens skip `guardrails.scan_output`. `rag_service` returns/yields raw quarantined chunks BEFORE sanitizing and shifts `[Source i]` indexes. | Filter chunks before yielding; buffer/scan stream chunks or redact post-chunk; sync citations |
| **SEC-H5** | `frontend/src/app/okf/page.tsx:726`, `app/api/okf_router.py:333,391` | **Stored XSS (`source_url` `javascript:` URI)**, unsanitized `Content-Disposition`, global `/stats` count leak across private packages, un-sanitized `/enrich`. | Allowlist `http:`/`https:` schemes; sanitize filename header; scope `/stats` |
| **SEC-H6** | `app/services/llm_service.py:326`, `rag_service.py:407-424`, `conversation_router.py:236` | **`system` role injection:** `_build_messages()` accepts `"system"` role from untrusted `conversation_history`; `AddMessageRequest` allows forging `system`/`assistant`; RAG flattens history inside user text. | Allowlist only `user`/`assistant` from clients; pass structured messages |
| **SEC-H7** | `app/api/database_router.py:62,197`, `query_router.py:236-267`, `tools.py:485-507` | **SSRF / arbitrary DB URIs & unsanitized `query_databricks`:** Admin conn strings accept `sqlite:///...` or internal URLs; `query_router /schema` connects BEFORE checking employee access; `query_databricks` bypasses `query_sanitizer`; MongoDB lacks collection RBAC/PII/audit. | Validate host/scheme allowlists; check perms before connecting; sanitize Databricks & Mongo |
| **SEC-H8** | `client/` (`662 MB`, untracked `client/config/.env`) | **Drifted unauthenticated fork:** `0/16` auth deps on `client/app/api/routes.py`, `0/1` on `ws_router.py`, zero RAG ACLs, `APP_HOST=0.0.0.0`, `client/config/.env` unignored by `client/.gitignore`. | Retire `client/` & rotate creds if ever shared |

---

## 3. Medium & Low Findings

- **Audit destruction (`app/db/models.py:59`):** `User.audit_logs` `cascade="all, delete-orphan"` wipes audit rows on `DELETE /users/{id}` despite `ondelete="SET NULL"`.
- **Missing JWT revocation on password change (`app/auth/router.py:271-310`):** `change-password` keeps old tokens valid; `PUT /me` skips `current_password` & audit.
- **Missing JWT `jti`/`iss`/`aud`/`nbf` (`app/auth/security.py:111-143`):** Same-second tokens collide on SHA-256 hash.
- **Missing rate limits:** `/refresh`, `/logout`, `/change-password` unthrottled; `anomaly_detector.MAX_QUERIES_PER_HOUR=500` dead code.
- **PII in query string (`app/api/security_router.py:56,68`):** `/scan/input` & `/scan/output` take `text` as query param (logs PII!).
- **Missing `PRAGMA foreign_keys=ON` (`app/db/database.py`):** Cascades unenforced at runtime.
- **Frontend token storage (`frontend/src/lib/auth.ts:44-74`):** JWTs in `localStorage` (XSS-exfiltratable).
- **`RequestSizeLimitMiddleware` gaps (`app/main.py:346-435`):** Fast-401 checks `Bearer ` syntax only; early `401`/`413` bypasses security headers/request ID/rate limit; duplicate `Content-Length` collapsed.
- **CORS & Headers (`app/main.py:223-233`):** `allow_credentials=True` + `allow_headers=["*"]`; no CSP/HSTS; deprecated `X-XSS-Protection`.
- **Hardcoded scratch creds (`scratch/test_endpoints.py:25,31`):** `admin123` / `employee123`.
- **Legacy `/static` (`app/main.py:493-503`):** Unauthenticated UI mounted at `/` loading Google Fonts CDN.
- **Missing `.gitignore` rule:** `secure_storage/` not ignored.
- **Positive verified controls:** Bounded `1 MiB` streaming uploads (`50 MiB → 1.01 MB` RAM, live TCP `413`), fail-closed Qdrant ACLs + post-filtering, `bcrypt`, `csv.ts` CWE-1236 neutralization, `MarkdownRenderer` safe (no `rehype-raw`), `seed_users.py` free of hardcoded passwords, `127.0.0.1` binding defaults.
