"""
Application configuration loaded from environment variables.
Uses pydantic-settings to validate and provide typed access to all config values.
"""

import secrets
from functools import lru_cache
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Ollama Configuration
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "qwen3:8b"

    # Application Settings
    APP_TITLE: str = "EurekaX Local LLM Assistant"
    APP_VERSION: str = "4.0.0"
    # Deployment mode: "development" | "production"
    # In production: strong persistent JWT_SECRET_KEY (>=32 chars) is mandatory and
    # ALLOW_UNSANDBOXED_PYTHON is unconditionally blocked.
    EUREKAX_ENV: str = "development"
    # Safe localhost default for offline/local deployments; set APP_HOST=0.0.0.0 explicitly for LAN/container use.
    APP_HOST: str = "127.0.0.1"
    APP_PORT: int = 8000

    # Qdrant Vector Database
    QDRANT_HOST: str = "localhost"
    QDRANT_PORT: int = 6333
    # Matches the existing qdrant_data/ collection ('sih_documents') and .env.example to prevent creating
    # a second orphaned collection. Rename only with a verified backup and reindex migration plan.
    QDRANT_COLLECTION_NAME: str = "sih_documents"

    # Embedding Model
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_DIMENSION: int = 384

    # Chunking Settings
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50

    # RAG Settings
    RAG_TOP_K: int = 5
    # Optional CPU cross-encoder reranker (lazy-loaded, local_files_only, graceful fallback)
    RAG_RERANK_ENABLED: bool = False
    RAG_RERANK_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    RAG_RERANK_TIMEOUT_SECONDS: float = 5.0
    RAG_RERANK_CANDIDATE_FACTOR: int = 2

    # Persistent LangGraph HITL Checkpointer (SQLite; set ":memory:" for ephemeral tests)
    LANGGRAPH_CHECKPOINT_DB: str = "data/langgraph_checkpoints.db"

    # Upload Settings
    UPLOAD_DIR: str = "uploads"
    MAX_FILE_SIZE_MB: int = 50

    # Tesseract OCR (Windows default path)
    TESSERACT_CMD: str = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

    # Step 3: Agentic Workflow
    SANDBOX_DIR: str = "sandbox"       # Python code execution sandbox
    WORKSPACE_DIR: str = "workspace"   # File agent working directory
    # Security: fail closed when Docker sandbox is unavailable.
    # Only set True on an isolated single-user developer machine if explicitly accepted.
    ALLOW_UNSANDBOXED_PYTHON: bool = False

    # Optional Fernet key for encrypting DataSource.connection_config at rest (urlsafe base64 32-byte key).
    DATA_SOURCE_ENCRYPTION_KEY: str = ""
    # Optional previous Fernet key(s) (comma-separated) accepted during zero-downtime key rotation.
    DATA_SOURCE_ENCRYPTION_KEY_PREVIOUS: str = ""
    # Mandatory encryption for credential-bearing connection_config writes (fail closed when key missing).
    REQUIRE_CONNECTION_ENCRYPTION: bool = True

    # LangGraph Settings
    MAX_AGENT_ITERATIONS: int = 10
    AGENT_TIMEOUT_SECONDS: int = 600

    # Databricks / Delta Lake (optional — Data Agent)
    DATABRICKS_HOST: str = ""
    DATABRICKS_TOKEN: str = ""
    DATABRICKS_HTTP_PATH: str = ""
    DATABRICKS_CATALOG: str = ""
    DATABRICKS_SCHEMA: str = ""

    # MongoDB (optional)
    MONGODB_URI: str = "mongodb://localhost:27017"
    MONGODB_DEFAULT_DB: str = ""

    # JWT / Authentication
    # IMPORTANT: Set a persistent random secret in .env for production/multi-restart sessions:
    # python -c "import secrets; print(secrets.token_urlsafe(48))"
    JWT_SECRET_KEY: str = Field(default_factory=lambda: secrets.token_urlsafe(48))
    # Optional previous JWT secret(s) (comma-separated) accepted for verification during zero-downtime rotation.
    JWT_SECRET_KEY_PREVIOUS: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440  # 24 hours — survives between-day sessions
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # Optional native MySQL governance & auto-ingest connection URIs (set in .env if used)
    EUREKAX_MYSQL_URL: str = ""
    EUREKAX_WATCHDOG_MYSQL_URL: str = ""
    EUREKAX_MYSQL_USER_PASSWORD: str = ""

    # CORS — allowed frontend origins (comma-separated in .env)
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:8000,http://127.0.0.1:8000"

    # Optional decoupled AEGIS security control-plane HTTP integration (zero cross-imports).
    # Disabled by default so EurekaX runs completely standalone.
    AEGIS_ENABLED: bool = False
    AEGIS_BASE_URL: str = "http://127.0.0.1:9000"
    AEGIS_API_KEY: str = ""
    AEGIS_TIMEOUT_SECONDS: float = 5.0

    # Database URL (for catalog/external queries, defaults to local SQLite)
    DATABASE_URL: str = "sqlite+aiosqlite:///data/eurekax.db"


@lru_cache()
def get_settings() -> Settings:
    """Return cached settings instance (singleton pattern)."""
    return Settings()
