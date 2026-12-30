"""
Catalog Tool — provides Data Governance Catalog context and safe SQL execution
for the Data Agent fallback path.
"""

import json
import re

from sqlalchemy import select

from app.config import get_settings
from app.db.database import async_session
from app.db.models import Permission
from app.security.query_sanitizer import query_sanitizer
from app.services.catalog_service import catalog_service
from app.services.sql_service import sql_service


async def _permitted_entry_ids(db, *, user_id: str | None, user_role: str) -> set[int] | None:
    if user_role == "admin":
        return None
    if not user_id:
        return set()
    res = await db.execute(
        select(Permission.resource_id).where(
            Permission.user_id == user_id,
            Permission.resource_type == "catalog_entry",
        )
    )
    out: set[int] = set()
    for (rid,) in res.all():
        try:
            out.add(int(rid))
        except (TypeError, ValueError):
            continue
    return out


async def get_catalog_context(*, user_id: str | None = None, user_role: str = "employee") -> str:
    """Return a prompt string describing ONLY SQL tables the caller is authorized to view."""
    settings = get_settings()
    mysql_url = (settings.EUREKAX_MYSQL_URL or "").strip()
    dialect = "MySQL" if mysql_url else "SQLite"

    async with async_session() as db:
        entries = await catalog_service.list_entries(db)
        permitted = await _permitted_entry_ids(db, user_id=user_id, user_role=user_role)
        if permitted is not None:
            entries = [e for e in entries if e["id"] in permitted]

        context = f"Internal Data Catalog Schema ({dialect}):\n"
        context += f"Use standard {dialect} SQL syntax (read-only SELECT only) to query the tables below.\n\n"
        if not entries:
            return context + "(No authorized catalog tables available for this user.)\n"

        for e in entries:
            if not mysql_url or e.get("data_source_id") == "sql" or "MySQL" in e.get("description", ""):
                context += f"Table: {e['table_name']}\n"
                context += f"Description: {e['description']}\n"
                if e.get("schema"):
                    context += f"Columns: {json.dumps(e['schema'])}\n"
                context += "\n"
        return context


async def execute_catalog_query(sql: str, user_role: str = "employee", user_id: str | None = None) -> str:
    """
    Validate and execute a SQL query against MySQL (if configured) or local SQLite
    with sanitizer, internal-table, and catalog RBAC enforcement.
    """
    check = query_sanitizer.sanitize_sql(sql, role=user_role)
    if not check.is_safe:
        return f"Blocked SQL query: {check.blocked_reason}"

    internal_check = query_sanitizer.check_internal_tables(sql, role=user_role)
    if not internal_check.is_safe:
        return f"Blocked SQL query: {internal_check.blocked_reason}"

    settings = get_settings()
    mysql_url = (settings.EUREKAX_MYSQL_URL or "").strip()
    source_name = "mysql" if mysql_url else "local"
    conn_url = mysql_url if mysql_url else None

    try:
        async with async_session() as db:
            if user_role != "admin":
                entries = await catalog_service.list_entries(db)
                permitted = await _permitted_entry_ids(db, user_id=user_id, user_role=user_role) or set()
                for entry in entries:
                    if entry["id"] not in permitted:
                        if re.search(rf"\b{re.escape(entry['table_name'])}\b", sql, re.IGNORECASE):
                            return f"Blocked SQL query: unauthorized dataset '{entry['table_name']}'"

            result = await sql_service.execute(
                db,
                sql=sql,
                source_name=source_name,
                connection_string=conn_url,
                user_id=user_id,
                user_role=user_role,
                enforce_read_only=(user_role != "admin"),
            )
            if not result.get("success"):
                return f"Error executing SQL: {result.get('error')}"

            from app.security.guardrails import guardrails
            rows_json = json.dumps(result.get("rows", [])[:50], default=str)
            scan = guardrails.scan_output(rows_json, role=user_role)
            return scan.sanitized_text if scan.sanitized_text is not None else rows_json
    except Exception as e:
        return f"Error executing SQL: {e}"
