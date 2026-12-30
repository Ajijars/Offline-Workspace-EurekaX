"""
Optional CPU Cross-Encoder Reranker Service for RAG retrieval.

Hardware profile target: Ryzen 7 7735HS / 16 GB RAM / RTX 4050 6 GB VRAM.
Runs strictly on CPU (device="cpu") so it consumes ZERO GPU VRAM.

Safety & resilience guarantees:
- Lazy-loaded only when RAG_RERANK_ENABLED=True and rerank() is called.
- Uses local_files_only=True by default so offline mode never hangs trying to reach HuggingFace.
- Bounded timeout via single-worker ThreadPoolExecutor.
- Falls back gracefully to original hybrid (dense+BM25) ordering if weights/package
  are unavailable or inference times out.
"""

from __future__ import annotations

import concurrent.futures
import logging
import threading
import time
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)


class RerankerService:
    """Lazy CPU cross-encoder reranker with bounded timeout and graceful fallback."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._load_attempted = False
        self._load_error: str | None = None

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    def status(self) -> dict[str, Any]:
        cfg = get_settings()
        return {
            "enabled": bool(cfg.RAG_RERANK_ENABLED),
            "model": cfg.RAG_RERANK_MODEL,
            "device": "cpu",
            "loaded": self.is_loaded,
            "load_attempted": self._load_attempted,
            "load_error": self._load_error,
        }

    def _ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._load_attempted:
            return False
        with self._lock:
            if self._model is not None:
                return True
            if self._load_attempted:
                return False
            self._load_attempted = True
            cfg = get_settings()
            try:
                from sentence_transformers import CrossEncoder
                self._model = CrossEncoder(
                    cfg.RAG_RERANK_MODEL,
                    device="cpu",
                    max_length=512,
                    local_files_only=True,
                )
                logger.info("[Reranker] Loaded CPU cross-encoder '%s'", cfg.RAG_RERANK_MODEL)
                return True
            except Exception as exc:
                self._load_error = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "[Reranker] CPU cross-encoder unavailable offline (%s); using hybrid score order.",
                    type(exc).__name__,
                )
                return False

    def rerank(
        self,
        query: str,
        chunks: list[dict[str, Any]],
        *,
        top_k: int | None = None,
        timeout_seconds: float | None = None,
    ) -> list[dict[str, Any]]:
        """
        Rerank candidate chunks on CPU and return up to `top_k`.
        Always preserves original chunks in original order on fallback/error/timeout.
        """
        cfg = get_settings()
        limit = max(1, int(top_k or cfg.RAG_TOP_K))
        if not chunks:
            return []
        if not cfg.RAG_RERANK_ENABLED or not self._ensure_loaded():
            return chunks[:limit]

        timeout = float(timeout_seconds if timeout_seconds is not None else cfg.RAG_RERANK_TIMEOUT_SECONDS)
        pairs = [(query, str(c.get("chunk_text") or c.get("text") or "")) for c in chunks]
        t0 = time.monotonic()

        def _predict() -> list[float]:
            raw_scores = self._model.predict(pairs, show_progress_bar=False)
            return [float(s) for s in raw_scores]

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(_predict)
                scores = fut.result(timeout=max(0.1, timeout))
        except Exception as exc:
            logger.warning("[Reranker] Reranking failed/timed out (%s); falling back to hybrid order.", type(exc).__name__)
            return chunks[:limit]

        if len(scores) != len(chunks):
            logger.warning("[Reranker] Score length mismatch (%d != %d); falling back.", len(scores), len(chunks))
            return chunks[:limit]

        enriched: list[dict[str, Any]] = []
        for chunk, r_score in zip(chunks, scores):
            copy = dict(chunk)
            copy["rerank_score"] = round(r_score, 5)
            enriched.append(copy)
        enriched.sort(key=lambda item: item["rerank_score"], reverse=True)
        logger.debug(
            "[Reranker] Reranked %d chunks in %.1f ms (top_k=%d)",
            len(chunks),
            (time.monotonic() - t0) * 1000,
            limit,
        )
        return enriched[:limit]


reranker_service = RerankerService()
