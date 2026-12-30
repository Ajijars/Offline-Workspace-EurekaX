"""
FastAPI Application Entry Point.

Configures the app, mounts static files, includes API routes (LLM + RAG),
and sets up CORS, security headers, GZip, and rate limiting middleware.
"""

import logging
import uuid
from collections import OrderedDict
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse, JSONResponse
from starlette.middleware.gzip import GZipMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.rate_limit import limiter

from app.config import get_settings
from app.api.routes import router as api_router
from app.api.routes import rag_router
from app.api.routes import agent_router
from app.auth.router import auth_router
from app.api.governance_router import governance_router
from app.api.security_router import security_router
from app.api.query_router import query_router
from app.api.workspace_router import workspace_router
from app.api.pipeline_router import pipeline_router
from app.api.jobs_router import jobs_router
from app.api.database_router import database_router
from app.api.okf_router import okf_router
from app.api.ws_router import ws_router
from app.api.conversation_router import conversation_router

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(name)s │ %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# Load settings
settings = get_settings()


# ──────────────────────────────────────────────
# Lifespan (replaces deprecated @app.on_event)
# ──────────────────────────────────────────────

_WEAK_JWT_LITERALS = frozenset({
    "eurekax-super-secret-change-me-in-production",
    "change-me",
    "changeme",
    "secret",
    "dev-secret",
    "your-secret-key",
    "placeholder",
})


def validate_jwt_startup_config(cfg, *, env_override: bool | None = None) -> dict[str, str]:
    """
    Validate JWT_SECRET_KEY strength and persistence requirements at startup.
    Fails closed (raises RuntimeError) when EUREKAX_ENV=production and the secret
    is missing, ephemeral, too short (<32 chars), or matches a known weak placeholder.
    Never logs or includes the secret value itself.
    """
    import os
    env_name = (cfg.EUREKAX_ENV or "development").strip().lower()
    is_prod = env_name == "production"
    dotenv_has_jwt = False
    if env_override is None:
        dotenv_path = Path(".env")
        if dotenv_path.exists():
            try:
                dotenv_has_jwt = any(
                    line.strip().startswith("JWT_SECRET_KEY=") and line.split("=", 1)[1].strip()
                    for line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines()
                )
            except Exception:
                pass
        configured = bool(os.getenv("JWT_SECRET_KEY", "").strip()) or dotenv_has_jwt
    else:
        configured = env_override

    secret = (cfg.JWT_SECRET_KEY or "").strip()
    is_weak = (len(secret) < 32) or (secret.lower() in _WEAK_JWT_LITERALS)

    if is_prod:
        if not configured:
            raise RuntimeError(
                "EUREKAX_ENV=production requires a persistent JWT_SECRET_KEY in environment/.env "
                "(generate with: python -c \"import secrets; print(secrets.token_urlsafe(48))\")."
            )
        if is_weak:
            raise RuntimeError(
                "EUREKAX_ENV=production rejects weak/placeholder JWT_SECRET_KEY (<32 chars or default placeholder)."
            )
        return {"status": "ok", "env": env_name}

    if not configured:
        logger.warning(
            "⚠ JWT_SECRET_KEY is not set in environment/.env — using an ephemeral random key. "
            "Tokens will become invalid on server restart!"
        )
        return {"status": "ephemeral", "env": env_name}
    if is_weak:
        logger.error(
            "✗ JWT_SECRET_KEY is weak or using a default placeholder! "
            "Rotate immediately with: python -c \"import secrets; print(secrets.token_urlsafe(48))\" "
            "(EUREKAX_ENV=production will refuse startup with this secret)."
        )
        return {"status": "weak", "env": env_name}
    return {"status": "ok", "env": env_name}


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Modern lifespan handler — replaces deprecated @app.on_event("startup").
    Startup logic runs before 'yield', shutdown logic runs after.
    """
    # ── Startup ──
    validate_jwt_startup_config(settings)

    from app.db.database import init_db
    await init_db()

    logger.info("=" * 55)
    logger.info(f"  {settings.APP_TITLE} v{settings.APP_VERSION}")
    logger.info(f"  Ollama URL   : {settings.OLLAMA_BASE_URL}")
    logger.info(f"  Model        : {settings.OLLAMA_MODEL}")
    logger.info(f"  Qdrant       : {settings.QDRANT_HOST}:{settings.QDRANT_PORT}")
    logger.info(f"  Embedding    : {settings.EMBEDDING_MODEL}")
    logger.info(f"  Chunk Size   : {settings.CHUNK_SIZE} (overlap: {settings.CHUNK_OVERLAP})")
    logger.info("=" * 55)

    # Ensure uploads directory exists
    upload_path = Path(settings.UPLOAD_DIR)
    upload_path.mkdir(parents=True, exist_ok=True)
    logger.info(f"Upload dir: {upload_path.absolute()}")

    # Check Ollama
    from app.services.llm_service import ollama_service
    is_healthy = await ollama_service.check_health()

    if is_healthy:
        logger.info("✓ Ollama is reachable and ready")
        # Pre-warm default model into GPU VRAM in background so first user request is instant
        import asyncio
        async def _warm_ollama():
            try:
                logger.info(f"Pre-warming Ollama model '{settings.OLLAMA_MODEL}' into GPU memory...")
                await ollama_service.generate(prompt="ping", model=settings.OLLAMA_MODEL)
                logger.info(f"✓ Ollama model '{settings.OLLAMA_MODEL}' pinned in GPU VRAM (keep_alive=forever)")
            except Exception as e:
                logger.warning(f"Ollama pre-warm notice: {e}")
        asyncio.create_task(_warm_ollama())
    else:
        logger.warning(
            "✗ Ollama is NOT reachable at %s. "
            "Start it with: ollama serve",
            settings.OLLAMA_BASE_URL,
        )

    # Check Qdrant & initialize collection
    try:
        from app.services.vector_service import vector_service
        qdrant_healthy = await vector_service.check_health()

        if qdrant_healthy:
            logger.info("✓ Qdrant is reachable and ready")
            # Initialize collection
            await vector_service.init_collection()
        else:
            logger.warning(
                "✗ Qdrant is NOT reachable at %s:%s. "
                "Start it with: docker-compose up -d",
                settings.QDRANT_HOST,
                settings.QDRANT_PORT,
            )
    except Exception as e:
        logger.warning(f"✗ Qdrant check failed: {e}")

    logger.info("─" * 55)
    logger.info("  RAG Pipeline : Ready (upload documents to get started)")
    logger.info("  Agent System : Ready (LangGraph multi-agent workflow)")
    logger.info("─" * 55)

    # Pre-warm embedding model in background so first upload has no cold-start delay
    try:
        import asyncio
        from app.services.embedding_service import embedding_service
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, embedding_service._load_model)
        loop.run_in_executor(None, embedding_service._load_sparse_model)
        logger.info("✓ Embedding models warming up in background")
    except Exception as emb_err:
        logger.warning(f"Embedding model warmup error: {emb_err}")

    # Pre-compile LangGraph
    try:
        from app.agents.graph import agent_graph
        if agent_graph is not None:
            logger.info("✓ LangGraph agent workflow compiled and ready")
        else:
            logger.warning("✗ LangGraph agent workflow failed to compile")
    except Exception as ag_err:
        logger.warning(f"✗ LangGraph init error: {ag_err}")

    # Start scheduler if APScheduler is installed
    try:
        from app.services.scheduler_service import scheduler_service
        scheduler_service.start()
        await scheduler_service.load_persisted_jobs()
    except Exception as sched_err:
        logger.warning(f"Scheduler init notice: {sched_err}")

    yield  # ── App runs here ──

    # ── Shutdown ──
    try:
        from app.services.scheduler_service import scheduler_service
        scheduler_service.stop()
    except Exception:
        pass
    logger.info("EurekaX shutting down...")


# ──────────────────────────────────────────────
# Create FastAPI App (with lifespan)
# ──────────────────────────────────────────────

app = FastAPI(
    title=settings.APP_TITLE,
    version=settings.APP_VERSION,
    description=(
        "EurekaX — Offline AI Workbench powered by Ollama. "
        "RAG Pipeline | LangGraph Multi-Agent Orchestration | Open Knowledge Format."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)


# ──────────────────────────────────────────────
# Rate Limiter
# ──────────────────────────────────────────────

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)


# ──────────────────────────────────────────────
# Middleware Stack
# ──────────────────────────────────────────────

# 1. Request ID tracing — adds X-Request-ID to every request/response
@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4())[:12])
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


# 2. Security headers — defense-in-depth
@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    # Allow same-origin microphone so browser SpeechRecognition voice input works
    response.headers["Permissions-Policy"] = "camera=(), microphone=(self), geolocation=()"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


# 3. Idempotency middleware — caches uncompressed JSON responses with LRU cache
class _LRUCache(OrderedDict):
    """Simple LRU cache with max size."""
    def __init__(self, maxsize=256):
        super().__init__()
        self.maxsize = maxsize

    def get_entry(self, key):
        if key in self:
            self.move_to_end(key)
            return self[key]
        return None

    def set_entry(self, key, value):
        if key in self:
            self.move_to_end(key)
        self[key] = value
        if len(self) > self.maxsize:
            self.popitem(last=False)

_idempotency_cache = _LRUCache(maxsize=512)


@app.middleware("http")
async def idempotency_middleware(request: Request, call_next):
    import hashlib as _hashlib

    idem_key = request.headers.get("Idempotency-Key")
    if not idem_key or request.method not in ("POST", "PUT", "PATCH"):
        return await call_next(request)

    # Bind cache key to authenticated caller identity (SHA-256 of Authorization header),
    # query string, and request body hash so one user can NEVER replay another user's response.
    auth_raw = (request.headers.get("Authorization") or "").strip()
    if not auth_raw:
        return await call_next(request)
    auth_scope = _hashlib.sha256(auth_raw.encode("utf-8")).hexdigest()[:16]
    # Note: Starlette caches request.body() in memory; only hash when Content-Length <= 1 MiB
    cl_raw = request.headers.get("Content-Length")
    body_hash = "stream"
    if cl_raw and cl_raw.isdigit() and int(cl_raw) <= 1024 * 1024:
        req_bytes = await request.body()
        body_hash = _hashlib.sha256(req_bytes).hexdigest()[:16]
    cache_key = f"{auth_scope}:{request.method}:{request.url.path}?{request.url.query}:{body_hash}:{idem_key}"
    cached = _idempotency_cache.get_entry(cache_key)
    if cached is not None:
        import time as _time
        if _time.monotonic() - cached.get("ts", 0) < 300:
            return Response(
                content=cached["body"],
                status_code=cached["status_code"],
                media_type=cached["media_type"],
                headers={**cached["headers"], "X-Idempotent-Replay": "true"},
            )

    response = await call_next(request)

    # Cache successful uncompressed JSON responses by reading the body once and replaying raw bytes
    content_type = response.headers.get("content-type", "")
    content_encoding = response.headers.get("content-encoding", "")
    if response.status_code < 400 and "application/json" in content_type and not content_encoding:
        import time as _time
        body = b""
        async for chunk in response.body_iterator:
            body += chunk if isinstance(chunk, bytes) else chunk.encode()

        preserved_headers = {
            k: v for k, v in response.headers.items()
            if k.lower() not in ("content-length", "content-encoding")
        }
        _idempotency_cache.set_entry(cache_key, {
            "body": body,
            "status_code": response.status_code,
            "media_type": "application/json",
            "headers": preserved_headers,
            "ts": _time.monotonic(),
        })
        return Response(
            content=body,
            status_code=response.status_code,
            media_type="application/json",
            headers=preserved_headers,
        )

    return response


# 4. GZip compression for responses > 1KB (registered AFTER idempotency so it compresses OUTSIDE it)
class StreamingAwareGZipMiddleware:
    """
    GZip middleware that skips compression for SSE streaming and WebSocket endpoints.
    Standard Starlette GZipMiddleware buffers streaming chunks inside gzip.GzipFile,
    preventing real-time token-by-token streaming to the browser.
    """
    def __init__(self, app, minimum_size: int = 1000, compresslevel: int = 9):
        self.app = app
        self.gzip_middleware = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            path = scope.get("path", "")
            if "stream" in path:
                await self.app(scope, receive, send)
                return
        elif scope["type"] == "websocket":
            await self.app(scope, receive, send)
            return

        await self.gzip_middleware(scope, receive, send)

app.add_middleware(StreamingAwareGZipMiddleware, minimum_size=1000)


# 4b. Request-size enforcement at the API boundary (fast-rejects oversized bodies before parsing)
class _RequestBodyTooLarge(Exception):
    pass


class RequestSizeLimitMiddleware:
    """
    Enforces bounded HTTP request body sizes before multipart parsing or handler execution.

    Allows small multipart framing overhead above MAX_FILE_SIZE_MB (and 10 MB for OKF imports)
    while exact file-byte limits remain enforced during bounded streaming inside upload handlers.
    """

    _MULTIPART_OVERHEAD_BYTES = 2 * 1024 * 1024  # 2 MiB for form boundaries/headers
    _OKF_IMPORT_MAX_BODY_BYTES = 11 * 1024 * 1024  # 10 MiB file + 1 MiB framing
    _AUTH_REQUIRED_UPLOAD_PATHS = frozenset({"/api/rag/upload", "/api/agent/upload"})

    def __init__(self, app):
        self.app = app

    def _max_bytes_for_path(self, path: str) -> int:
        if path == "/api/okf/import":
            return self._OKF_IMPORT_MAX_BODY_BYTES
        return get_settings().MAX_FILE_SIZE_MB * 1024 * 1024 + self._MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = (scope.get("path") or "").rstrip("/")
        method = (scope.get("method") or "").upper()
        max_bytes = self._max_bytes_for_path(path)
        raw_headers = scope.get("headers") or []
        cl_values = [v for k, v in raw_headers if k.lower() == b"content-length"]
        headers = {k.lower(): v for k, v in raw_headers}

        # Reject ambiguous duplicate Content-Length headers
        if len(cl_values) > 1 and len({v.strip() for v in cl_values}) > 1:
            resp = JSONResponse(
                status_code=400,
                content={"detail": "Conflicting Content-Length headers"},
                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
            )
            await resp(scope, receive, send)
            return

        # Fast-reject unauthenticated uploads before multipart body parsing/spooling
        if method == "POST" and path in self._AUTH_REQUIRED_UPLOAD_PATHS:
            auth_header = headers.get(b"authorization", b"").strip()
            if not auth_header or not auth_header.lower().startswith(b"bearer ") or not auth_header[7:].strip():
                resp = JSONResponse(
                    status_code=401,
                    content={"detail": "Authentication required"},
                    headers={
                        "WWW-Authenticate": "Bearer",
                        "X-Content-Type-Options": "nosniff",
                        "Cache-Control": "no-store",
                    },
                )
                await resp(scope, receive, send)
                return

        raw_cl = cl_values[0] if cl_values else None

        if raw_cl is not None:
            try:
                content_length = int(raw_cl.decode("ascii").strip())
            except Exception:
                resp = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header"},
                )
                await resp(scope, receive, send)
                return
            if content_length < 0:
                resp = JSONResponse(
                    status_code=400,
                    content={"detail": "Invalid Content-Length header"},
                )
                await resp(scope, receive, send)
                return
            if content_length > max_bytes:
                max_mb = max_bytes / (1024 * 1024)
                resp = JSONResponse(
                    status_code=413,
                    content={
                        "detail": f"Request body too large. Max allowed at API boundary: {max_mb:.1f} MB",
                    },
                )
                await resp(scope, receive, send)
                return

        received_bytes = 0
        exceeded = False
        response_started = False
        replaced_with_413 = False

        async def _send_413():
            max_mb = max_bytes / (1024 * 1024)
            resp = JSONResponse(
                status_code=413,
                content={
                    "detail": f"Request body too large. Max allowed at API boundary: {max_mb:.1f} MB",
                },
                headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
            )
            await resp(scope, receive, send)

        async def bounded_receive():
            nonlocal received_bytes, exceeded
            message = await receive()
            if message.get("type") == "http.request":
                received_bytes += len(message.get("body") or b"")
                if received_bytes > max_bytes:
                    exceeded = True
                    raise _RequestBodyTooLarge()
            return message

        async def tracked_send(message):
            nonlocal response_started, replaced_with_413
            if exceeded:
                # Starlette's multipart/form parser converts receive() exceptions into HTTP 400;
                # override that response with the accurate HTTP 413 once (only if not yet started).
                if not response_started and not replaced_with_413 and message.get("type") == "http.response.start":
                    replaced_with_413 = True
                    response_started = True
                    await _send_413()
                return
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, bounded_receive, tracked_send)
        except _RequestBodyTooLarge:
            if not response_started:
                await _send_413()


app.add_middleware(RequestSizeLimitMiddleware)


# 5. CORS — driven by settings.CORS_ORIGINS
_cors_origins = [
    origin.strip()
    for origin in settings.CORS_ORIGINS.split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"],
    allow_headers=["*"],
)


# ──────────────────────────────────────────────
# Routes & Static Files
# ──────────────────────────────────────────────

# Include all API routers
app.include_router(auth_router)
app.include_router(api_router)
app.include_router(rag_router)
app.include_router(agent_router)
app.include_router(governance_router)
app.include_router(security_router)
app.include_router(query_router)
app.include_router(workspace_router)
app.include_router(pipeline_router)
app.include_router(jobs_router)
app.include_router(database_router)
app.include_router(okf_router)
app.include_router(ws_router)
app.include_router(conversation_router)

# Legacy app/static UI is unauthenticated and loads external Google Fonts CDN; disabled safely.
# The active canonical frontend runs in frontend/ (Next.js 16).
@app.get("/", include_in_schema=False)
async def root():
    """Redirect root to API documentation (active UI lives in frontend/)."""
    return RedirectResponse(url="/docs")


# ──────────────────────────────────────────────
# Structured Error Responses
# ──────────────────────────────────────────────

@app.exception_handler(404)
async def not_found_handler(request: Request, exc):
    return JSONResponse(
        status_code=404,
        content={
            "error": {
                "code": "NOT_FOUND",
                "message": f"Resource not found: {request.url.path}",
                "request_id": getattr(request.state, "request_id", "unknown"),
            }
        },
    )


@app.exception_handler(500)
async def internal_error_handler(request: Request, exc):
    logger.error(f"Internal server error on {request.url.path}: {exc}", exc_info=True)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "INTERNAL_ERROR",
                "message": "An unexpected error occurred. Check server logs.",
                "request_id": getattr(request.state, "request_id", "unknown"),
            }
        },
    )
