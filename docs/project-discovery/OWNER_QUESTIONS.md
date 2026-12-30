# EurekaX — Genuine Unresolved Owner Questions

**Audit Date:** 2026-12-21  
Only questions that **cannot** be answered from source code, configuration, Git history, tests, or documentation:

1. **Git Index & `secure_storage` Datasets:** Pre-existing `D  .env` is staged and `secure_storage/dataset/Amazon1.csv` + `amazon.csv` are deleted in the working tree. Should those CSV deletions be committed, restored from `origin`, or ignored via `.gitignore`?
2. **Legacy `client/` & `..\client_repo_temp\`:** Does any separate LAN client PC still deploy from `EurekaX\client\` or `Offline-workbench-copy.git`? If not, confirm approval to archive/delete both (reclaiming `~662 MB`) and remove the partial-sync block in `run.ps1`.
3. **Orphaned Personal Files on Disk:** `uploads/` holds `17` files (only 5 unique SHA-256 — personal resumes & academic reports) and `workspace/agent_files/` holds `7` files (including personal resume & attendance PDF), while Qdrant `sih_documents` has `0` rows. Should these files be wiped, moved outside the repo, or re-indexed?
4. **Legacy `app/static/` UI:** Should `GET /` and `/static/*` be removed (redirecting `/` to OpenAPI `/docs` or frontend `:3000`), or do you still need a minimal backend-served HTML UI?
5. **External Integrations Scope:** Which optional connectors are genuinely required for your target deployment — MySQL, MongoDB, Databricks, `watchdog_service` drop-folder ingest? (Unneeded ones should be isolated or removed to shrink attack surface and dependencies.)
6. **Multi-Tenancy & Role Model:** Is EurekaX single-tenant (2 roles: `admin`, `employee`) for a single organization, or do you require true multi-tenant `tenant_id` columns in SQLite and a 5-role hierarchy (`SuperAdmin`, `Admin`, `Manager`, `Employee`, `Restricted`)?
7. **`execute_python` Without Docker:** When Docker Desktop is unavailable on a developer laptop, should `execute_python` **fail closed** (block execution entirely) or allow host subprocess execution strictly behind an explicit `EUREKAX_ALLOW_UNSANDBOXED_PYTHON=true` opt-in for single-user dev?
8. **Git History / Secret Rotation:** Have `.env` secrets or `EUREKAX_MYSQL_USER_PASSWORD` ever been committed or pushed to `origin` (`Offline-Workspace-EurekaX.git`) or `eureka-backup` (`EurekaX_Offline_Industry_Workspace`)? (If yes, rotate all credentials immediately.)
9. **Auth Cookie vs. `localStorage`:** For LAN/production deployment behind TLS, do you want to migrate frontend JWT storage from `localStorage` to `HttpOnly; Secure; SameSite=Lax` cookies (requires CSRF protection)?
10. **WebSocket Chat (`WS /ws/chat/{session_id}`):** Since `frontend/src/` has zero WebSocket callers (uses SSE only), should `/ws/chat/{session_id}` be retired or kept and adopted by the frontend?
