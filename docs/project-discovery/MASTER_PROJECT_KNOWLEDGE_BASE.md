# EurekaX — Master Project Knowledge Base (Index & Report Reconciliation)

**Audit Date:** 2026-12-21  
**Project Root:** `C:\EurekaX_Offline_Workspace\EurekaX` (`main` @ `78634d5`, `113` dirty files, staged `D  .env`)  
**Discovery Mode:** Strictly read-only — **zero application files, configs, DBs, or Git commits modified.**  
**Coverage:** **100%** of project-owned folders and files inspected directly (176 core files + `client/` fork diff + `data/`/`qdrant_data/`/`uploads/`/`workspace/`/`secure_storage/` + sibling `..\client_repo_temp\`).

---

## 1. Report Index (All 17 Knowledge Base Documents)

1. [MASTER_PROJECT_OVERVIEW.md](MASTER_PROJECT_OVERVIEW.md) — Identity, stack, entry points, claims vs. reality
2. [COMPLETE_FOLDER_STRUCTURE.md](COMPLETE_FOLDER_STRUCTURE.md) — Complete directory tree & folder checklist
3. [FILE_BY_FILE_INVENTORY.md](FILE_BY_FILE_INVENTORY.md) — Complete file-by-file inventory (`176` core + `client/` summary)
4. [ARCHITECTURE_DEEP_DIVE.md](ARCHITECTURE_DEEP_DIVE.md) — Mermaid diagrams, startup, middleware, RAG/Agent flows
5. [FEATURE_COMPLETION_MATRIX.md](FEATURE_COMPLETION_MATRIX.md) — Strict 38-feature matrix (`2` `COMPLETE`, `21` `PARTIAL`, `15` `BROKEN` → `32.9%` weighted / `5.3%` strict)
6. [FRONTEND_ANALYSIS.md](FRONTEND_ANALYSIS.md) — All 18 pages, 19 components, 5 hooks, 6 libs, 3 stores, 78 REST calls
7. [BACKEND_API_ANALYSIS.md](BACKEND_API_ANALYSIS.md) — All 104 routes (103 HTTP + 1 WS) across 14 mounted routers
8. [DATABASE_DATA_FLOW.md](DATABASE_DATA_FLOW.md) — ER diagram, 17 ORM + 1 orphan table, Qdrant, file stores, SHA-256 baseline
9. [AI_ML_SYSTEM_ANALYSIS.md](AI_ML_SYSTEM_ANALYSIS.md) — Ollama, BGE/BM25, RAG, 9-node LangGraph, `tool_registry`, automation
10. [SECURITY_AUDIT.md](SECURITY_AUDIT.md) — Critical/High/Medium/Low evidence-based security findings
11. [DEPENDENCY_ENVIRONMENT_REPORT.md](DEPENDENCY_ENVIRONMENT_REPORT.md) — Python/Node drift, `.env` keys (no values), config mismatches
12. [TESTING_RUNTIME_STATUS.md](TESTING_RUNTIME_STATUS.md) — Actual `task-357`/`task-400`/discovery results & test blind spots
13. [UNUSED_DUPLICATE_CODE.md](UNUSED_DUPLICATE_CODE.md) — Obsolete files, dead routes/code, duplicate implementations
14. [BROKEN_INCOMPLETE_FEATURES.md](BROKEN_INCOMPLETE_FEATURES.md) — Confirmed broken defects, placeholders & missing capabilities
15. [TECHNICAL_DEBT_ROADMAP.md](TECHNICAL_DEBT_ROADMAP.md) — Phased P0→P3 remediation plan
16. [OWNER_QUESTIONS.md](OWNER_QUESTIONS.md) — 10 genuine unresolved owner decisions
17. **This document** — Central index & **Antigravity report-vs-code inconsistency audit**

---

## 2. Antigravity Report-vs-Code Inconsistency Audit (Cross-Referenced Against Actual Files)

| Prior Report / Artifact | Claim Made | Verified Reality (Direct Evidence) |
|---|---|---|
| `DEVELOPER_GUIDE.md`, `IMPLEMENTATION_ROADMAP.md`, `verification_report.md`, `audit_cleanup_report.md` | "`run.ps1` has UTF-8 BOM → `0` PS 5.1 parse errors" | **FALSE.** First 3 bytes are `23 20 3D` (no BOM). `[Parser]::ParseFile` reports **2 fatal parse errors** (`L193`, `L220`). Earlier edit stripped BOM! |
| `ARCHITECTURE.md`, `IMPLEMENTATION_ROADMAP.md`, `PERFORMANCE_REPORT.md`, `TESTING_REPORT.md`, `FINAL_PROJECT_REPORT.md`, `verification_report.md`, `audit_cleanup_report.md`, `combined_development_report.md` | "`20/20` static routes" | **FALSE.** `next build` (`task-357`) prints **`19`** routes (`18` `page.tsx` + `/_not-found`). |
| `FEATURE_INVENTORY.md`, `FINAL_PROJECT_REPORT.md`, `combined_development_report.md` | "`66` ESLint warnings, `73.382s` tests, `70.6%` weighted / `50.0%` strict" | **STALE / OPTIMISTIC.** Latest `task-357` = **`57` warnings**, `77.504s`. Strict code-verified score = **`32.9%` weighted / `5.3%` strict** (`FEATURE_COMPLETION_MATRIX.md`). Also `FEATURE_INVENTORY.md:59` still contains stray drafting text `"18 — wait: let's recount precisely!"`. |
| `verification_report.md` | "`~75` dirty files"; fast-401 not yet added | **STALE.** `git status --porcelain` = **`113`** dirty files; `app/main.py:367-375` already added syntax-only fast-401. |
| `SECURITY_REPORT.md`, `audit_cleanup_report.md` | "Zero hardcoded seed/repo credentials" (after deleting root `test_api.py`) | **INCOMPLETE.** `scratch/test_endpoints.py:25,31` still contains **`admin123` / `employee123`**! And prior security reports missed: `idempotency` cross-user leak, unauth `/logout` DoS, plaintext MySQL pw in `query_history`, `file_agent` cross-user R/W + notebook overwrite, `thread_id` HITL hijack, `User.audit_logs` wipe cascade, SQL internal table exposure & sanitizer bypasses, unredacted SSE PII, `okf` `javascript:` XSS, `rag_service` quarantined-chunk leak, `llm_service` `system` role injection. |
| `OFFLINE_COMPATIBILITY_REPORT.md` | "Zero Google Fonts CDN calls" | Only true for `frontend/src/`; **legacy `app/static/index.html:10-12` (served at `/`) loads `fonts.googleapis.com`!** |
| `README.md`, `DEPLOYMENT_GUIDE.md` | `requirements.txt` installs all deps incl. `APScheduler`; lists `langchain`/`langchain-ollama`/`PaddleOCR`; `client/server_info.json` | **`watchdog` is MISSING from `requirements.txt`** (directly imported by `watchdog_service.py`); `APScheduler` missing from `venv`; `PaddleOCR` absent; actual path is `client/config/server_info.json`; `client_repo_temp/` is a sibling folder outside `EurekaX/`. |
| `PROJECT_OVERVIEW.md` | 7 agent nodes, 1h/7d JWT, `/auth/*`, 6 DB models, 500/hr anomaly limit, `@retry` on 3 LLM methods, APScheduler fallback timer, 44 Python packages, 15 OKF endpoints, `SERVER_IP` proxy var, `15s` timeout, `/(rag)`/`/(agent)` routes, WebSocket UI, multi-stage backend Dockerfile, "feature-complete", `roles` table | **ALL 15 FALSE/STALE:** 9 graph nodes; 24h/30d JWT; `/api/auth/*`; 17 ORM tables; dead 500/hr counter; `@retry` on `_post_chat` only; **no** APScheduler fallback; 31 pkgs in `requirements.txt`; 16 OKF endpoints; `BACKEND_URL`; `600s` timeout; `/chat` only (0 WS refs in UI); single-stage backend `Dockerfile`; `frontend/Dockerfile` broken (`public/` missing); no `roles` table; `res.json` bug / unpersisted `/chat`. |
| `audit_cleanup_report.md` (Section 10) | `Sidebar.tsx` vs `ChatHeader.tsx` size mismatch noted later | Resolved by reading `llm_service.py`: backend returns `size` in **GB** (`ChatHeader` dividing by `1024**3` is the buggy side!). |
| `ARCHITECTURE.md` | "`18` tables in `eurekax.db`" | Actually **`17` ORM tables + `1` orphan unreferenced `sample_products` table**. |
| `app/services/scheduler_service.py:5`, `sql_service.py:2`, `catalog_service.py:30`, `watchdog_service.py:122`, `app/auth/router.py:13`, `sql-editor/page.tsx` | In-memory timer fallback; SQL caching; encrypted `connection_config`; auto-inferred schema; `DELETE` deactivates; syntax-highlighted SQL editor | **ALL 6 FALSE in actual implementation.** |
