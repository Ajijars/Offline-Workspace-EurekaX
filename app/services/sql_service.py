"""
SQL Service — generic SQL executor with query history and result caching.

Supports SQLite (local), and Databricks (via existing service).
Extensible for PostgreSQL/MySQL via SQLAlchemy connection strings.
"""

import asyncio
import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime, Integer, String, Text, select, desc, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.db.database import Base
from app.security.query_sanitizer import INTERNAL_APP_TABLES, query_sanitizer, redact_sql_for_history

logger = logging.getLogger(__name__)


def _sqlite_read_only_authorizer(
    action_code: int,
    arg1: Optional[str],
    arg2: Optional[str],
    db_name: Optional[str],
    _trigger_name: Optional[str],
) -> int:
    """
    SQLite C-level authorizer enforcing read-only access, blocking ATTACH/DETACH,
    PRAGMA mutations, and direct reads of internal application/security tables.
    """
    if action_code in (
        sqlite3.SQLITE_ATTACH,
        sqlite3.SQLITE_DETACH,
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_DROP_VIEW,
        sqlite3.SQLITE_DROP_TRIGGER,
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_CREATE_VIEW,
        sqlite3.SQLITE_CREATE_TRIGGER,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_REINDEX,
        sqlite3.SQLITE_PRAGMA,
        sqlite3.SQLITE_TRANSACTION,
    ):
        return sqlite3.SQLITE_DENY
    if action_code == sqlite3.SQLITE_READ and arg1 and arg1.lower() in INTERNAL_APP_TABLES:
        return sqlite3.SQLITE_DENY
    if action_code == sqlite3.SQLITE_FUNCTION and arg2 and arg2.lower() == "load_extension":
        return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


# ── Query History Model ──

class QueryHistory(Base):
    __tablename__ = "query_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(32), nullable=True)
    source_name = Column(String(255), nullable=False)
    query_text = Column(Text, nullable=False)
    status = Column(String(20), nullable=False)  # success, error
    row_count = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SavedQuery(Base):
    __tablename__ = "saved_queries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(String(32), nullable=True)
    name = Column(String(255), nullable=False)
    query_text = Column(Text, nullable=False)
    source_name = Column(String(255), nullable=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SQLService:
    """Execute SQL queries against various data sources."""

    async def execute(
        self, db: AsyncSession, *, sql: str, source_name: str = "local",
        connection_string: Optional[str] = None,
        user_id: Optional[str] = None, max_rows: int = 500,
        user_role: str = "employee",
        enforce_read_only: bool = False,
        record_history: bool = True,
    ) -> dict:
        """Execute a SQL query with authorizer/internal-table/redaction defenses."""
        start = time.monotonic()
        safe_max_rows = max(1, min(int(max_rows or 500), 5000))
        redacted_sql = redact_sql_for_history(sql)
        is_non_admin = (user_role != "admin") or enforce_read_only

        try:
            # Defense-in-depth at service execution boundary
            if is_non_admin:
                san = query_sanitizer.sanitize_sql(sql, role=user_role if user_role != "admin" else "employee")
                if not san.is_safe:
                    return {
                        "success": False,
                        "error": san.blocked_reason,
                        "columns": [],
                        "rows": [],
                        "duration_ms": int((time.monotonic() - start) * 1000),
                    }
                int_check = query_sanitizer.check_internal_tables(sql, role="employee")
                if not int_check.is_safe:
                    return {
                        "success": False,
                        "error": int_check.blocked_reason,
                        "columns": [],
                        "rows": [],
                        "duration_ms": int((time.monotonic() - start) * 1000),
                    }

            if source_name == "databricks":
                return await self._execute_databricks(sql, safe_max_rows, user_role=("employee" if is_non_admin else user_role))

            is_csv = False
            if not connection_string and source_name not in ("local", "databricks"):
                from app.services.catalog_service import DataSource, decrypt_connection_config
                source = (await db.execute(select(DataSource).where(DataSource.id == source_name))).scalar_one_or_none()
                if source:
                    if source.source_type == "csv":
                        is_csv = True
                    else:
                        config = decrypt_connection_config(source.connection_config)
                        connection_string = config.get("connection_string")

            if is_csv:
                import pandas as pd
                from pathlib import Path
                from app.services.catalog_service import catalog_service

                entries = await catalog_service.list_entries(db, source_id=source_name)
                dataset_root = (Path(__file__).parent.parent.parent / "secure_storage" / "dataset").resolve()
                conn = sqlite3.connect(":memory:")
                try:
                    loaded_tables: set[str] = set()
                    for entry in entries:
                        candidate = (dataset_root / Path(str(entry["table_name"])).name).resolve()
                        try:
                            candidate.relative_to(dataset_root)
                        except ValueError:
                            logger.warning("[SQL] Skipping unsafe catalog table path: %s", entry["table_name"])
                            continue
                        if not candidate.exists():
                            continue
                        table_name = candidate.stem
                        if table_name in loaded_tables:
                            continue
                        suffix = candidate.suffix.lower()
                        if suffix == ".csv":
                            df = await asyncio.to_thread(pd.read_csv, candidate)
                        elif suffix in (".xlsx", ".xls"):
                            df = await asyncio.to_thread(pd.read_excel, candidate)
                        else:
                            continue
                        # Load once per dataset (no duplicate stem + filename.csv tables)
                        df.to_sql(table_name, conn, index=False, if_exists="replace")
                        loaded_tables.add(table_name)

                    # Apply SQLite authorizer AFTER loading CSV tables to block ATTACH/PRAGMA/writes/internal tables
                    conn.set_authorizer(_sqlite_read_only_authorizer)

                    cursor = conn.cursor()
                    cursor.execute(sql)
                    if cursor.description:
                        columns = [desc[0] for desc in cursor.description]
                        rows = [self._serialize_row(columns, row) for row in cursor.fetchmany(safe_max_rows + 1)]
                        truncated = len(rows) > safe_max_rows
                        if truncated:
                            rows = rows[:safe_max_rows]
                        row_count = len(rows)
                    else:
                        columns = []
                        rows = []
                        row_count = cursor.rowcount
                        truncated = False
                finally:
                    conn.close()

            elif connection_string:
                # Dynamic external SQL connection (e.g., PostgreSQL, MySQL, external SQLite).
                # Note: DB-level read-only credentials remain the strongest boundary; below we
                # enforce dialect-appropriate read-only transactions & timeouts defense-in-depth.
                dialect_hint = connection_string.split(":", 1)[0].split("+", 1)[0].lower()
                engine = create_async_engine(connection_string, echo=False)
                try:
                    if is_non_admin:
                        async def _exec_external_ro():
                            async with engine.connect() as conn:
                                if dialect_hint in ("postgresql", "postgres"):
                                    await conn.execute(text("SET TRANSACTION READ ONLY"))
                                    await conn.execute(text("SET LOCAL statement_timeout = 15000"))
                                elif dialect_hint in ("mysql", "mariadb"):
                                    await conn.execute(text("SET TRANSACTION READ ONLY"))
                                    await conn.execute(text("SET SESSION max_execution_time = 15000"))
                                elif dialect_hint == "sqlite":
                                    await conn.execute(text("PRAGMA query_only = ON"))
                                else:
                                    raise PermissionError(
                                        f"Unsupported external SQL dialect '{dialect_hint}' for read-only non-admin execution. "
                                        "Use a dedicated read-only database credential or admin approval."
                                    )
                                result = await conn.execute(text(sql))
                                if result.returns_rows:
                                    cols = list(result.keys())
                                    fetched = [self._serialize_row(cols, row) for row in result.fetchmany(safe_max_rows + 1)]
                                    is_trunc = len(fetched) > safe_max_rows
                                    if is_trunc:
                                        fetched = fetched[:safe_max_rows]
                                    return cols, fetched, len(fetched), is_trunc
                                return [], [], 0, False

                        columns, rows, row_count, truncated = await asyncio.wait_for(_exec_external_ro(), timeout=15.0)
                    else:
                        async with engine.begin() as conn:
                            result = await asyncio.wait_for(conn.execute(text(sql)), timeout=30.0)
                            if result.returns_rows:
                                columns = list(result.keys())
                                rows = [self._serialize_row(columns, row) for row in result.fetchmany(safe_max_rows + 1)]
                                truncated = len(rows) > safe_max_rows
                                if truncated:
                                    rows = rows[:safe_max_rows]
                                row_count = len(rows)
                            else:
                                columns = []
                                rows = []
                                row_count = result.rowcount or 0
                                truncated = False
                finally:
                    await engine.dispose()
            else:
                # Local SQLite execution: enforce SQLite C-level authorizer for non-admin/read-only queries
                if is_non_admin:
                    sa_conn = await db.connection()
                    raw_driver_conn = await sa_conn.get_raw_connection()
                    aiosqlite_conn = getattr(raw_driver_conn, "driver_connection", None)
                    raw_sqlite = getattr(aiosqlite_conn, "_conn", None)
                    # Fallback via dedicated read-only sqlite3 URI when DB path is file-backed
                    db_url = str(db.bind.url) if db.bind is not None else ""
                    if db_url.startswith("sqlite") and ":memory:" not in db_url:
                        db_file = db_url.split("///", 1)[-1]
                        def _exec_ro():
                            ro_conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
                            try:
                                ro_conn.set_authorizer(_sqlite_read_only_authorizer)
                                cur = ro_conn.cursor()
                                cur.execute(sql)
                                if cur.description:
                                    cols = [d[0] for d in cur.description]
                                    fetched = [self._serialize_row(cols, r) for r in cur.fetchmany(safe_max_rows + 1)]
                                    is_trunc = len(fetched) > safe_max_rows
                                    if is_trunc:
                                        fetched = fetched[:safe_max_rows]
                                    return cols, fetched, len(fetched), is_trunc
                                return [], [], 0, False
                            finally:
                                ro_conn.close()
                        columns, rows, row_count, truncated = await asyncio.to_thread(_exec_ro)
                    else:
                        if raw_sqlite is not None:
                            raw_sqlite.set_authorizer(_sqlite_read_only_authorizer)
                        try:
                            result = await db.execute(text(sql))
                            if result.returns_rows:
                                columns = list(result.keys())
                                rows = [self._serialize_row(columns, row) for row in result.fetchmany(safe_max_rows + 1)]
                                truncated = len(rows) > safe_max_rows
                                if truncated:
                                    rows = rows[:safe_max_rows]
                                row_count = len(rows)
                            else:
                                columns, rows, row_count, truncated = [], [], 0, False
                        finally:
                            if raw_sqlite is not None:
                                raw_sqlite.set_authorizer(None)
                else:
                    result = await db.execute(text(sql))
                    if result.returns_rows:
                        columns = list(result.keys())
                        rows = [self._serialize_row(columns, row) for row in result.fetchmany(safe_max_rows + 1)]
                        truncated = len(rows) > safe_max_rows
                        if truncated:
                            rows = rows[:safe_max_rows]
                        row_count = len(rows)
                    else:
                        columns = []
                        rows = []
                        row_count = result.rowcount or 0
                        truncated = False
                    await db.commit()

            elapsed_ms = int((time.monotonic() - start) * 1000)

            if record_history:
                await self._save_history(
                    db, user_id=user_id, source_name=source_name,
                    query_text=redacted_sql, status="success",
                    row_count=row_count, duration_ms=elapsed_ms,
                )

            return {
                "success": True,
                "columns": columns,
                "rows": rows,
                "row_count": row_count,
                "duration_ms": elapsed_ms,
                "truncated": truncated,
            }

        except Exception as e:
            elapsed_ms = int((time.monotonic() - start) * 1000)
            err_msg = redact_sql_for_history(str(e))
            if record_history:
                await self._save_history(
                    db, user_id=user_id, source_name=source_name,
                    query_text=redacted_sql, status="error",
                    duration_ms=elapsed_ms, error_message=err_msg,
                )
            logger.error("[SQL] Query failed: %s", err_msg)
            return {
                "success": False,
                "error": err_msg,
                "columns": [],
                "rows": [],
                "duration_ms": elapsed_ms,
            }

    async def _execute_databricks(self, sql: str, max_rows: int, *, user_role: str = "employee") -> dict:
        """Delegate to the Databricks service."""
        from app.services.databricks_service import databricks_service
        return await asyncio.to_thread(databricks_service.execute_query, sql, max_rows=max_rows, user_role=user_role)

    @staticmethod
    def _serialize_row(columns: list[str], row) -> dict:
        from decimal import Decimal
        out = {}
        for col, val in zip(columns, row):
            if hasattr(val, "isoformat"):
                out[col] = val.isoformat()
            elif isinstance(val, Decimal):
                out[col] = float(val)
            elif isinstance(val, (bytes, bytearray)):
                out[col] = val.decode("utf-8", errors="replace")
            else:
                out[col] = val
        return out

    async def _save_history(self, db: AsyncSession, **kwargs) -> None:
        try:
            if "query_text" in kwargs and kwargs["query_text"]:
                kwargs["query_text"] = redact_sql_for_history(str(kwargs["query_text"]))
            if "error_message" in kwargs and kwargs["error_message"]:
                kwargs["error_message"] = redact_sql_for_history(str(kwargs["error_message"]))
            db.add(QueryHistory(**kwargs))
            await db.commit()
        except Exception:
            try:
                await db.rollback()
            except Exception:
                pass  # Don't fail queries because of history logging

    async def get_history(
        self, db: AsyncSession, *, user_id: Optional[str] = None, limit: int = 50,
    ) -> list[dict]:
        query = select(QueryHistory).order_by(desc(QueryHistory.created_at)).limit(limit)
        if user_id:
            query = query.where(QueryHistory.user_id == user_id)
        result = await db.execute(query)
        return [
            {
                "id": h.id, "source_name": h.source_name,
                "query_text": h.query_text, "status": h.status,
                "row_count": h.row_count, "duration_ms": h.duration_ms,
                "error_message": h.error_message,
                "created_at": h.created_at.isoformat() if h.created_at else "",
            }
            for h in result.scalars().all()
        ]

    async def save_query(
        self, db: AsyncSession, *, user_id: str, name: str,
        query_text: str, source_name: str = "", description: str = "",
    ) -> dict:
        sq = SavedQuery(
            user_id=user_id, name=name, query_text=query_text,
            source_name=source_name, description=description,
        )
        db.add(sq)
        await db.commit()
        await db.refresh(sq)
        return {"id": sq.id, "name": sq.name, "query_text": sq.query_text}

    async def get_saved_queries(
        self, db: AsyncSession, *, user_id: str,
    ) -> list[dict]:
        result = await db.execute(
            select(SavedQuery).where(SavedQuery.user_id == user_id).order_by(desc(SavedQuery.created_at))
        )
        return [
            {"id": s.id, "name": s.name, "query_text": s.query_text,
             "source_name": s.source_name, "description": s.description or ""}
            for s in result.scalars().all()
        ]

    async def get_schema(
        self, db: AsyncSession, connection_string: Optional[str] = None
    ) -> list[dict]:
        from sqlalchemy import inspect
        
        def sync_get_schema(conn):
            insp = inspect(conn)
            tables = insp.get_table_names()
            internal_tables = {
                "alembic_version", "query_history", "saved_queries", "users",
                "permissions", "data_sources", "catalog_entries", "audit_logs",
                "alerts", "security_alerts", "revoked_tokens", "pipelines",
                "pipeline_runs", "scheduled_jobs", "okf_packages", "okf_nodes",
                "okf_edges", "conversations", "messages",
            }
            result = []
            for t in tables:
                # Skip internal application tables
                if t in internal_tables:
                    continue
                cols = insp.get_columns(t)
                result.append({
                    "table_name": t,
                    "columns": [{"name": c["name"], "type": str(c["type"])} for c in cols]
                })
            return result

        try:
            if connection_string:
                engine = create_async_engine(connection_string, echo=False)
                try:
                    async with engine.connect() as conn:
                        schema = await conn.run_sync(sync_get_schema)
                finally:
                    await engine.dispose()
                return schema
            else:
                conn = await db.connection()
                schema = await conn.run_sync(sync_get_schema)
                return schema
        except Exception as e:
            logger.error(f"[SQL] Schema introspection failed: {e}")
            return []


sql_service = SQLService()
