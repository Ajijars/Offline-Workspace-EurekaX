# EurekaX — Remaining Work (Updated Post Master Pass)

**Date:** 2026-12-22

1. **Operator Secrets & Rotation (P0/P1):** Store offline recovery copy of `DATA_SOURCE_ENCRYPTION_KEY` / `.env` and rotate external MySQL/MongoDB credentials previously stored in plaintext.
2. **Live Daemons & TLS (P1 — Blocked):** Start Ollama & Docker for live E2E (chat, streaming, RAG, Vision, containerized `execute_python`, `frontend/Dockerfile` build); deploy TLS reverse proxy before non-loopback exposure.
3. **Playwright Execution (P2 — Not Tested):** Run `npm install -D @playwright/test && npx playwright install chromium && npx playwright test` against an isolated test DB/server.
4. **Optional Offline Reranker Weights (P2):** Cache `cross-encoder/ms-marco-MiniLM-L-6-v2` locally and set `RAG_RERANK_ENABLED=true` to benchmark retrieval recall/latency on CPU.
5. **Legacy & Git Review (Owner Decision):** Review staged `D  .env`, deleted `secure_storage/dataset/*.csv`, `client/` (`662 MB`), `..\client_repo_temp\`, `uploads/`, `workspace/agent_files/`, `app/static/`, `watchdog_service.py`, and `scratch/` before committing.
6. **Multi-Tenancy Architecture (Owner Decision):** Currently single-tenant, multi-user; see `docs/MULTI_TENANCY_ARCHITECTURE.md` before any SaaS migration.
