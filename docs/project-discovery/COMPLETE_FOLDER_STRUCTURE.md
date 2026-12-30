# EurekaX — Complete Folder Structure & Inspection Checklist

**Root:** `C:\EurekaX_Offline_Workspace\EurekaX`  
**Audit Date:** 2026-12-21  
**Coverage:** **100% of project-owned folders visited** (excluding internals of third-party `node_modules/`, `.next/`, `venv/`, `.git/`, `__pycache__/`).

> **Note on sibling outside repo:** `C:\EurekaX_Offline_Workspace\client_repo_temp\` (0.82 MB, 2-commit Git clone of `Offline-workbench-copy.git`: `e985cc4`, `f99516a`) is an older Sept 18–22 snapshot of `client/` without `app/`.

---

## 1. Complete Directory Tree (Active Repo + Ignored/Generated)

```text
EurekaX/                              (21 root files)
├── .git/                             [third-party/VCS metadata — inspected via git status/log/diff]
├── app/                              (61 files — active FastAPI backend + legacy static UI)
│   ├── agents/                       (14 files — LangGraph multi-agent system & tools)
│   ├── api/                          (13 files — HTTP/SSE/WS routers & schemas)
│   ├── auth/                         (3 files — JWT auth, bcrypt, revocation)
│   ├── db/                           (3 files — async SQLAlchemy engine & core ORM)
│   ├── security/                     (4 files — guardrails, query sanitizer, anomaly detector)
│   ├── services/                     (17 files — core business, RAG, DB, workflow services)
│   └── static/                       (3 files — LEGACY v3.0 unauthenticated HTML UI)
│       ├── css/                      (styles.css)
│       └── js/                       (app.js)
├── client/                           (137 files, 662.24 MB — OBSOLETE drifted fork)
│   ├── app/                          (61 files + 4 stray .pyc outside __pycache__)
│   │   ├── agents/, api/, auth/, db/, security/, services/, static/{css,js}/
│   ├── certs/                        (README_CERTS.md only)
│   ├── config/                       (.env [untracked!], .env.client, server_info.json)
│   ├── frontend/                     (Next.js fork + node_modules 424.79 MB + .next 235.58 MB)
│   │   └── src/app/                  (incl. EMPTY aws/ dir!)
│   ├── nginx/                        (nginx.conf)
│   └── scripts/                      (4 PS1 scripts)
├── data/                             (2 sqlite files + 5 EMPTY subdirs)
│   ├── csv/, excel/, json/, mongodb/, sql/  (ALL EMPTY)
├── docs/project-discovery/           (created by this discovery pass — 17 reports)
├── frontend/                         (65 project files — active Next.js 16 frontend)
│   ├── .next/                        [generated build output — verified 19 static routes]
│   ├── node_modules/                 [third-party npm packages — not opened]
│   └── src/                          (53 source files)
│       ├── app/                      (layout.tsx, globals.css, 18 page.tsx routes)
│       │   ├── admin/, admin-home/, audit/, chat/, dashboard/, databases/
│       │   ├── employee-home/, governance/, history/, jobs/, login/, monitoring/
│       │   ├── okf/, pipelines/, security/, sql-editor/, workspace/
│       ├── components/               (19 files)
│       │   ├── agent/ (3), auth/ (1), chat/ (5), layout/ (4), rag/ (4), ui/ (2)
│       ├── hooks/                    (5 files)
│       ├── lib/                      (6 files)
│       └── stores/                   (3 files)
├── qdrant_data/                      (3 files — local Qdrant vector store, 0 rows)
│   └── collection/sih_documents/     (storage.sqlite — 2,105,344 B, 0 points)
├── sandbox/                          (1 leftover file: _agent_exec.py, 20 B)
├── scratch/                          (6 obsolete manual scripts; 3 Git-tracked!)
├── scripts/                          (6 operational/seeding scripts)
├── secure_storage/dataset/           (2 files: reliance_retail_synthetic_data.xlsx, _mongodb.json)
├── tests/                            (2 test modules: 35 tests total)
├── uploads/                          (17 files, ONLY 5 unique SHA-256 — orphaned PII!)
├── venv/                             [third-party Python 3.11.9 venv — stale C:\SIH_Project\venv refs]
└── workspace/                        (10 files — runtime agent files + notebooks)
    ├── agent_files/                  (7 files incl. personal resumes/attendance PDF/dupes)
    └── notebooks/                    (1 notebook json + .versions_bdbcf1263490/1 snapshot)
```

---

## 2. Folder-by-Folder Inspection Checklist & Analysis

| Folder | Status | Layer | Files | Purpose & Why It Exists | Dependents | Active? | Duplicated? | Obsolete/Incomplete? | Organization & Remaining Work |
|---|---|---|---:|---|---|---|---|---|---|
| `(root)` | Inspected | Infra/Docs | 21 | Config, Docker, PS1 launchers, `requirements.txt`, 13 docs | Whole repo | Yes | Docs overlap (`PROJECT_OVERVIEW` vs 10 new docs) | `run.ps1` broken (no BOM); `.env` staged `D`; `.gitignore` misses `secure_storage/` | Move/archive old `PROJECT_OVERVIEW.md`; fix `run.ps1` |
| `app/` | Inspected | Backend Core | 4 | FastAPI bootstrap (`main.py`, `config.py`, `rate_limit.py`, `__init__.py`) | All routers/tests | Yes | None | `DATABASE_URL` unused; `RequestSizeLimitMiddleware` gaps | Clean; split middleware into `app/middleware/` later |
| `app/agents/` | Inspected | AI / Orchestration | 14 | 9-node LangGraph multi-agent workflow, tool registry, concrete tools | `routes.py`, `ws_router.py`, `notebook_service`, `pipeline_service` | Yes | `route_to_agent` vs `graph.py`; `file_agent` arg schema mismatch | `planner` output dead; `tool_registry` unenforced; `python -I` fallback RCE | High priority security refactor |
| `app/api/` | Inspected | HTTP / WS API | 13 | 103 HTTP + 1 WS route across 14 mounted FastAPI routers | `app/main.py`, `frontend/` | Yes | `database_router` vs `query_router` heavily duplicated | `HealthResponse` unused; `/scan/*` query-param bug; `/ws` unused by UI | Merge DB/query routers, standardize error envelopes |
| `app/auth/` | Inspected | Security / Auth | 3 | Registration, login, JWT refresh rotation, persistent revocation, user mgmt | 11 routers, `main.py` | Yes | None | Unauth `/logout` DoS; no `jti`; password change skips revocation | Clean layout; harden routes |
| `app/db/` | Inspected | Persistence | 3 | Async SQLAlchemy engine, `Base`, `init_db`, `User`/`Permission`/`AuditLog` | 21 `app/` files | Yes | None | `PRAGMA foreign_keys` off; `User.audit_logs` cascade wipes audit trail | Add Alembic migrations + FK pragma |
| `app/security/` | Inspected | AppSec Guards | 4 | Guardrails, SQL/Mongo sanitizer, anomaly detector | Routers, agents, services | Yes | Overlaps future AEGIS | Fail-open `role=="employee"`; sanitizer bypasses; dead 500/hr counter | Harden fail-closed `role!="admin"` |
| `app/services/` | Inspected | Business / Data | 17 | RAG, vector, embedding, doc, LLM, SQL, Mongo, Databricks, OKF, notebooks, pipelines, scheduler, audit, catalog, conversations, watchdog | Routers, agents, scripts | Mostly (`watchdog` unused) | `_utcnow`/`_uuid`, `_serialize_row`, `CronTrigger`, Qdrant stats | `watchdog` unwired + missing req; `APScheduler` absent; plaintext creds | Move blocking I/O off event loop |
| `app/static/` | Inspected | Legacy UI | 3 | Old v3.0 single-page HTML/CSS/JS UI mounted at `/` | `app/main.py:493-503` | Mounted, **broken** | Duplicate of `frontend/` | 10 unauth fetches (401), Google Fonts CDN, fake `uploadAgentFiles` | Remove mount & redirect `/` to docs/health or frontend |
| `client/` | Inspected | Legacy Fork | 137 | Obsolete LAN client fork mutated into drifted full-stack copy (662 MB) | `run.ps1` partial sync only | Partial sync only | **Massive duplicate** of `app/` + `frontend/` | 40 diverged backend, 33 diverged frontend, unauth routes, untracked `client/config/.env`, 4 stray `.pyc`, empty `aws/` | Archive/delete; keep only thin nginx/TLS docs if needed |
| `data/` | Inspected | Local Storage | 2+5 empty | `eurekax.db` (18 tables) + `chinook.sqlite` (11 tables); 5 empty drop folders | `database.py`, `sql_service`, `watchdog` | Yes (`eurekax.db`) | None | 5 empty subdirs; orphan `sample_products` table | Back up & retain; do not touch |
| `frontend/` | Inspected | UI Root | 12 | Next.js 16 config, TS, ESLint, Dockerfile, lockfile | Build & runtime | Yes | None | `Dockerfile` copies missing `public/`; `README.md` boilerplate | Add/remove `public/` COPY line |
| `frontend/src/app/` | Inspected | UI Pages | 20 | `layout.tsx`, `globals.css` (4,036 L), 18 `page.tsx` routes | Browser users | Yes | Local `API_BASE`, `StatusBadge`, `getTimeAgo`, `generateSql` | 12 pages fetch pre-guard; 12 undefined CSS vars; `okf` XSS/bugs | Decompose `okf` (898 L) & `databases` (828 L) |
| `frontend/src/components/` | Inspected | UI Components | 19 | `agent` (3), `auth` (1), `chat` (5), `layout` (4), `rag` (4), `ui` (2) | `src/app/` | Yes (`TypingIndicator` unreachable) | `Sidebar` vs `ChatHeader` duplicate models/`ThemeToggle` | `WelcomeScreen` stale closure; `ChatInput` missing stop/MIME | Clean a11y + consolidate header/sidebar |
| `frontend/src/hooks/` | Inspected | UI Hooks | 5 | `useChat`, `useDocuments`, `useHealth`, `useKeyboardShortcuts`, `useToast` | Components/pages | Yes | None | `stopStreaming` unused; `Ctrl+K` no modal | Fix timers cleanup + wire stop button |
| `frontend/src/lib/` | Inspected | UI Utilities | 6 | `api`, `auth`, `constants`, `csv`, `resilientFetch`, `types` | Hooks/pages/stores | Yes | `fetchDirectWithAuth` vs `authFetch` vs `makeResilientAuthFetch`; `decodeJWTPayload` | `localStorage` tokens; refresh race; unencoded IDs | Merge fetch helpers + single refresh lock |
| `frontend/src/stores/` | Inspected | UI State | 3 | Zustand `appStore`, `authStore`, `themeStore` | Whole UI | Yes | `decodeJWTPayload` duplicated | `authStore` clears session on transient network error; ephemeral msgs | Persist active conversation via API |
| `qdrant_data/` | Inspected | Vector Storage | 3 | Local Qdrant SQLite (`sih_documents`, `0` rows, `dim=384`, sparse `"sparse"`) | `vector_service.py` | Yes (fallback/local) | None | Empty (`0` vectors) while `uploads/` holds 17 orphaned files | Reconcile orphan uploads |
| `sandbox/` | Inspected | Runtime Temp | 1 | Leftover `_agent_exec.py` (`print('hello world')`, 20 B) | `tools.execute_python` | Runtime target | None | Stale artifact | Clean up stale file (gitignored) |
| `scratch/` | Inspected | Dev Scratch | 6 | Ad-hoc manual test scripts (3 Git-tracked!) | None | No | Obsoleted by `tests/` | All 6 broken/unauth; `test_endpoints.py` has `admin123`/`employee123` | `git rm` tracked scripts & remove folder |
| `scripts/` | Inspected | Ops/Seed | 6 | DB seeding, MySQL registration, dataset download, Ollama setup | Operators | Manual | Overlapping seed scripts | Non-idempotent seeds; `seed_catalog` destructive; offline break in `download_datasets` | Make idempotent; add tests |
| `secure_storage/` | Inspected | Sample Datasets | 2 | Synthetic Reliance Retail `.xlsx` & `.json` (`Amazon*.csv` deleted in working tree) | `sql_service`, `scripts/` | Yes | None | **NOT in `.gitignore`**; Dockerfile bakes into image | Add policy decision on dataset tracking |
| `tests/` | Inspected | Automated QA | 2 | `test_production_checks.py` (27) + `test_master_features.py` (8) = `35` tests | `unittest` | Yes | None | Missing live Ollama, Docker, PS1, E2E, Playwright, sanitizer-bypass tests | Expand security & UI E2E coverage |
| `uploads/` | Inspected | Runtime Uploads | 17 | Uploaded documents (**12 duplicates** — only 5 unique SHA-256!) | `document_service`, `rag_service` | Runtime target | 12 exact duplicate files | Orphaned real personal resumes/reports while Qdrant has `0` rows | Triage personal PII & clear test dupes |
| `workspace/` | Inspected | Runtime Files | 10 | `output.txt` (0 B), 7 `agent_files/` (incl. dupes & PII PDFs), 1 notebook + 1 snapshot | `file_agent`, `notebook_service` | Yes | 2 dup PNGs in `agent_files/` | Shared across users (no per-user folder isolation!) | Partition by `user_id` |
| `venv/`, `frontend/node_modules/`, `frontend/.next/`, `__pycache__/`, `.git/` | Cataloged | Generated / 3rd-party | N/A | Python 3.11.9 venv (stale `C:\SIH_Project\venv`), npm deps, Next.js build, bytecode, Git | Runtime/Build/VCS | Yes | `client/frontend/node_modules` & `.next` duplicate `660 MB` | Rebuild `EurekaX\venv` & install `APScheduler` | Never inspect vendor internals |
