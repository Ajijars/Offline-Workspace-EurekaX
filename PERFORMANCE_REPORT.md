# EurekaX — Performance Report

**Date:** 2026-12-21  
**Reference Hardware:** AMD Ryzen 7 7735HS (8C/16T) · NVIDIA RTX 4050 Laptop (6 GB VRAM) · 16 GB DDR5 RAM · 512 GB SSD

## 1. Measured Metrics (This Session)

| Metric | Measured Result | Notes |
|---|---|---|
| FastAPI live startup WorkingSet RAM (before background embedding load completes) | `400.6 – 403.7 MB` | `uvicorn app.main:app`, local Qdrant + SQLite + LangGraph |
| FastAPI live WorkingSet RAM (after `bge-small-en-v1.5` + `Qdrant/bm25` warm-up & 55 MiB reject) | `545.4 MB` | CPU-mode embeddings (`torch 2.14.0+cpu`) |
| Upload peak RAM (`50 MiB` simulated file vs `1 MiB` limit) | **`1.01 MB`** (`2` reads, `1,048,577` B) | Down from unbounded full-file buffering (`10 MiB` → `10.00 MB`) |
| Upload reject latency (`55 MiB` chunked TCP multipart) | Fast `413` (`0` ASGI errors) | Immediate `/api/health` → `200` |
| Backend full test suite (`35` tests) | `73.382s` | Includes bcrypt hashing + SQLite setup + temp Qdrant |
| Next.js `tsc --noEmit` | Exit `0` | TypeScript `5` |
| Next.js production build (`20/20` static routes) | `~1.3s` compile + `6.8s` TS + `0.76s` SSG | Turbopack standalone output |
| Duplicate `/api/rag/documents` fetch removed | Eliminated from `Sidebar.tsx` | Stops wasted request on non-RAG pages |

## 2. Known Bottlenecks & Recommendations

- **Ollama VRAM saturation (`qwen3:8b` pinned `keep_alive: -1`):** Uses `~5.2–5.5 GB` of `6 GB` VRAM; switching to `qwen2.5vl:7b` (`6.0 GB`) swaps heavily. Replace `keep_alive: -1` with idle unload (`5–10m`) when multi-model switching is used.
- **`run.ps1` launches `npm run dev` instead of `.next/standalone/server.js`:** Switching production runs to standalone Node reduces dev-server RAM footprint significantly.
- **Unmeasured live latencies (`Ollama` offline):** Chat first-token latency, live RAG end-to-end latency, multi-agent duration, and concurrent Ollama throughput remain `NOT TESTED` until Ollama daemon is started.
- **Per-user SHA-256 dedup:** Avoids re-chunking and re-embedding identical uploads for the same owner/tenant.
