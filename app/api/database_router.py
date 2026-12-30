"""
Database Connectivity Router — MongoDB + SQL unified API.

Endpoints:
    POST /api/db/mongodb/connect     – Connect to MongoDB (admin only)
    GET  /api/db/mongodb/status      – Check MongoDB connection status
    GET  /api/db/mongodb/databases   – List MongoDB databases
    GET  /api/db/mongodb/collections – List collections in a database
    GET  /api/db/mongodb/schema      – Infer schema of a collection
    POST /api/db/mongodb/query       – Execute find query
    POST /api/db/mongodb/aggregate   – Execute aggregation pipeline
    POST /api/db/sql/execute         – Execute SQL query
    GET  /api/db/sql/history         – Get query history
    GET  /api/db/status              – Overall DB connectivity status
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user, require_admin
from app.db.database import get_db
from app.db.models import User

logger = logging.getLogger(__name__)

database_router = APIRouter(prefix="/api/db", tags=["Database Connectivity"])


# ── Request / Response Schemas ──

class MongoConnectRequest(BaseModel):
    connection_string: str = Field(..., description="MongoDB connection URI")


class MongoQueryRequest(BaseModel):
    database: str
    collection: str
    filter: dict = Field(default_factory=dict)
    projection: Optional[dict] = None
    sort: Optional[list] = None
    limit: int = Field(default=100, le=1000)


class MongoAggregateRequest(BaseModel):
    database: str
    collection: str
    pipeline: list[dict]


class SQLExecuteRequest(BaseModel):
    sql: str = Field(..., min_length=1)
    source_name: str = "local"
    connection_string: Optional[str] = None
    max_rows: int = Field(default=500, le=5000)

# ── MongoDB Endpoints ──

@database_router.post("/mongodb/connect")
async def mongodb_connect(
    body: MongoConnectRequest,
    admin: User = Depends(require_admin),
):
    """Connect to a MongoDB instance (admin only)."""
    from app.services.mongodb_service import mongodb_service

    if not mongodb_service.available:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="pymongo is not installed. Run: pip install pymongo",
        )

    success = mongodb_service.connect(body.connection_string)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to connect to MongoDB. Check your connection string.",
        )

    databases = mongodb_service.list_databases()
    logger.info("[DB Router] MongoDB connected by admin %s", admin.username)
    return {
        "status": "connected",
        "databases": databases,
    }


@database_router.get("/mongodb/status")
async def mongodb_status(user: User = Depends(get_current_user)):
    """Check if MongoDB is connected."""
    from app.services.mongodb_service import mongodb_service

    if not mongodb_service.available:
        return {"available": False, "connected": False, "reason": "pymongo not installed"}

    connected = mongodb_service._client is not None
    if connected:
        try:
            mongodb_service._client.admin.command("ping")
        except Exception:
            connected = False

    return {"available": True, "connected": connected}


@database_router.get("/mongodb/databases")
async def mongodb_databases(user: User = Depends(get_current_user)):
    """List all MongoDB databases."""
    from app.services.mongodb_service import mongodb_service
    databases = mongodb_service.list_databases()
    return {"databases": databases}


@database_router.get("/mongodb/collections")
async def mongodb_collections(
    database: str,
    user: User = Depends(get_current_user),
):
    """List collections in a MongoDB database."""
    from app.services.mongodb_service import mongodb_service
    collections = mongodb_service.list_collections(database)
    return {"database": database, "collections": collections}


@database_router.get("/mongodb/schema")
async def mongodb_schema(
    database: str,
    collection: str,
    user: User = Depends(get_current_user),
):
    """Infer the schema of a MongoDB collection."""
    from app.services.mongodb_service import mongodb_service
    schema = mongodb_service.infer_schema(database, collection)
    return {"database": database, "collection": collection, "fields": schema}


@database_router.post("/mongodb/query")
async def mongodb_query(
    body: MongoQueryRequest,
    user: User = Depends(get_current_user),
):
    """Execute a sanitized find query on a MongoDB collection."""
    import json
    from app.security.anomaly_detector import anomaly_detector
    from app.security.query_sanitizer import query_sanitizer
    from app.services.mongodb_service import mongodb_service

    allowed, reason = anomaly_detector.check_rate_limit(user.id)
    if not allowed:
        raise HTTPException(status_code=429, detail=reason)

    check = query_sanitizer.sanitize_mongodb(
        json.dumps({"filter": body.filter, "projection": body.projection, "sort": body.sort}),
        role=user.role,
    )
    if not check.is_safe:
        raise HTTPException(status_code=403, detail=check.blocked_reason)

    return mongodb_service.execute_find(
        database=body.database,
        collection=body.collection,
        filter_doc=body.filter,
        projection=body.projection,
        sort=body.sort,
        limit=body.limit,
    )


@database_router.post("/mongodb/aggregate")
async def mongodb_aggregate(
    body: MongoAggregateRequest,
    user: User = Depends(get_current_user),
):
    """Execute a sanitized aggregation pipeline on a MongoDB collection."""
    import json
    from app.security.anomaly_detector import anomaly_detector
    from app.security.query_sanitizer import query_sanitizer
    from app.services.mongodb_service import mongodb_service

    allowed, reason = anomaly_detector.check_rate_limit(user.id)
    if not allowed:
        raise HTTPException(status_code=429, detail=reason)

    check = query_sanitizer.sanitize_mongodb(json.dumps(body.pipeline), role=user.role)
    if not check.is_safe:
        raise HTTPException(status_code=403, detail=check.blocked_reason)

    return mongodb_service.execute_aggregate(
        database=body.database,
        collection=body.collection,
        pipeline=body.pipeline,
    )


# ── SQL Endpoints ──

@database_router.post("/sql/execute")
async def sql_execute(
    body: SQLExecuteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Execute a SQL query with rate limiting, sanitization, RBAC, PII scan, and audit logging."""
    import json
    import re
    from sqlalchemy import select
    from app.db.models import Permission
    from app.security.anomaly_detector import anomaly_detector
    from app.security.guardrails import guardrails
    from app.security.query_sanitizer import query_sanitizer
    from app.services.audit_service import audit_service
    from app.services.catalog_service import catalog_service
    from app.services.sql_service import sql_service

    if body.connection_string and user.role != "admin":
        raise HTTPException(status_code=403, detail="Only admins may supply custom connection strings")

    allowed, reason = anomaly_detector.check_rate_limit(user.id)
    if not allowed:
        raise HTTPException(status_code=429, detail=reason)

    sanitize = query_sanitizer.sanitize_sql(body.sql, role=user.role)
    if not sanitize.is_safe:
        await audit_service.log(
            db, user_id=user.id, action="blocked_query", resource_type="sql",
            details={"reason": sanitize.blocked_reason, "sql": body.sql[:500]},
        )
        raise HTTPException(status_code=403, detail=sanitize.blocked_reason)

    internal_chk = query_sanitizer.check_internal_tables(body.sql, role=user.role)
    if not internal_chk.is_safe:
        await audit_service.log(
            db, user_id=user.id, action="blocked_query", resource_type="sql",
            details={"reason": internal_chk.blocked_reason},
        )
        raise HTTPException(status_code=403, detail=internal_chk.blocked_reason)

    if user.role != "admin":
        all_entries = await catalog_service.list_entries(db)
        perm_res = await db.execute(
            select(Permission.resource_id).where(
                Permission.user_id == user.id,
                Permission.resource_type == "catalog_entry",
            )
        )
        permitted_ids = {int(r[0]) for r in perm_res.all()}
        for entry in all_entries:
            if entry["id"] not in permitted_ids:
                if re.search(rf"\b{re.escape(entry['table_name'])}\b", body.sql, re.IGNORECASE):
                    await audit_service.log(
                        db, user_id=user.id, action="blocked_query", resource_type="sql",
                        details={"reason": "unauthorized_dataset", "table": entry["table_name"]},
                    )
                    raise HTTPException(
                        status_code=403,
                        detail=f"Access denied: You do not have permission to query dataset '{entry['table_name']}'",
                    )

    result = await sql_service.execute(
        db,
        sql=body.sql,
        source_name=body.source_name,
        connection_string=body.connection_string,
        user_id=user.id,
        max_rows=body.max_rows,
        user_role=user.role,
        enforce_read_only=(user.role != "admin"),
    )

    await audit_service.log(
        db, user_id=user.id, action="sql_query", resource_type="sql",
        details={"source": body.source_name, "rows": result.get("row_count", 0)},
    )

    if result.get("rows"):
        rows_str = json.dumps(result["rows"], default=str)
        scan_res = guardrails.scan_output(rows_str, role=user.role)
        if not scan_res.is_safe:
            try:
                result["rows"] = json.loads(scan_res.sanitized_text or rows_str)
            except json.JSONDecodeError:
                result["rows"] = [{"error": "Output redacted due to PII violations."}]

    return result


@database_router.get("/sql/history")
async def sql_history(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    limit: int = 50,
):
    """Get SQL query history for the current user."""
    from app.services.sql_service import sql_service
    safe_limit = max(1, min(int(limit or 50), 200))
    history = await sql_service.get_history(db, user_id=user.id, limit=safe_limit)
    return {"history": history}


# ── Combined Status ──

@database_router.get("/status")
async def db_status(user: User = Depends(get_current_user)):
    """Get overall database connectivity status."""
    from app.services.mongodb_service import mongodb_service

    mongo_connected = False
    mongo_available = mongodb_service.available
    if mongo_available and mongodb_service._client is not None:
        try:
            mongodb_service._client.admin.command("ping")
            mongo_connected = True
        except Exception:
            pass

    return {
        "mongodb": {
            "available": mongo_available,
            "connected": mongo_connected,
        },
        "sql": {
            "available": True,
            "connected": True,  # SQLite is always available
            "engine": "SQLite (local)",
        },
    }
