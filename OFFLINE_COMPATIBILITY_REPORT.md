# EurekaX — Offline Compatibility Report

> **Historical snapshot (2026-12-21):** Note that `Ollama`, `Docker`, and `APScheduler` remain offline/uninstalled; see [`REMAINING_WORK.md`](REMAINING_WORK.md) (2026-12-22).

**Date:** 2026-12-21

## 1. Component-by-Component Offline Verification

| Component | Offline Ready? | Verified Evidence / Exception |
|---|---|---|
| Local LLM (`qwen3:8b`, `qwen2.5-coder:7b`, `qwen2.5vl:7b`) | **Yes (models on disk)** | All 3 manifests verified under `%USERPROFILE%\.ollama\models\manifests\registry.ollama.ai\library\`; Ollama `0.40.15` installed (daemon currently stopped) |
| Dense embeddings (`BAAI/bge-small-en-v1.5`) | **Yes (cached)** | Loaded cleanly offline on live startup (`dim=384, device=cpu`) |
| Sparse embeddings (`Qdrant/bm25`) | **Yes (cached)** | Loaded cleanly offline on live startup |
| Vector store (`qdrant_data/collection/sih_documents`) | **Yes** | Embedded local Qdrant storage; `PRAGMA integrity_check == ok` |
| App database (`data/eurekax.db`) | **Yes** | Local SQLite; `PRAGMA integrity_check == ok` |
| Auth, RBAC, Guardrails, Tool Registry, Notebooks, Pipelines | **Yes** | Pure local Python + SQLite + JSON |
| Frontend typography & assets | **Yes** | Zero Google Fonts CDN calls in `frontend/src` (`layout.tsx` & `globals.css` use local system font stack) |
| External UI links | **Cosmetic exception** | `frontend/src/app/page.tsx:19` links out to GitHub documentation (`target="_blank"`); `okf/page.tsx:791` is only an input placeholder `"https://..."` |
| `PaddleOCR` / `Tesseract` | **Partial** | `PaddleOCR` downloads weights on first uncached use; `Tesseract` requires local Windows install |
| `APScheduler==3.10.4` | **Needs offline wheel** | Listed in `requirements.txt`, not currently installed in `venv` |
| Optional DBs (Databricks, remote MySQL/MongoDB) | **Network optional** | Disabled/unused unless configured in `.env` |
| Air-gapped machine install | **Not packaged yet** | No bundled offline Python wheelhouse / npm tarball cache in repo |
