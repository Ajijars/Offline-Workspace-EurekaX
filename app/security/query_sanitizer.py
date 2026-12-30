"""
Query Sanitizer — validate and restrict SQL/MongoDB queries by user role.

Uses comment stripping + fail-closed role enforcement (role != "admin") +
strict internal-table & ATTACH/PRAGMA protections + credential redaction.
"""

import re
import logging
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


INTERNAL_APP_TABLES: frozenset[str] = frozenset({
    "alembic_version",
    "query_history",
    "saved_queries",
    "users",
    "permissions",
    "data_sources",
    "catalog_entries",
    "audit_logs",
    "alerts",
    "security_alerts",
    "revoked_tokens",
    "pipelines",
    "pipeline_runs",
    "scheduled_jobs",
    "okf_packages",
    "okf_nodes",
    "okf_edges",
    "conversations",
    "messages",
    "sqlite_master",
    "sqlite_schema",
    "sqlite_temp_master",
    "sqlite_temp_schema",
})


@dataclass
class SanitizeResult:
    is_safe: bool = True
    blocked_reason: str = ""
    warnings: list[str] = field(default_factory=list)


_SQL_BLOCK_COMMENT_RE = re.compile(r"/\*[\s\S]*?\*/")
_SQL_LINE_COMMENT_RE = re.compile(r"(?:--|#).*?(?=\n|$)")
_SQL_STRING_LITERAL_RE = re.compile(r"'(?:''|[^'])*'")


def _strip_sql_comments(query: str, replacement: str = " ") -> str:
    """Replace SQL comments with space or empty string so tokens like DR/**/OP cannot evade checks."""
    no_block = _SQL_BLOCK_COMMENT_RE.sub(replacement, query)
    return _SQL_LINE_COMMENT_RE.sub(replacement, no_block)


def redact_sql_for_history(sql: str) -> str:
    """Redact plaintext secrets/passwords from SQL strings prior to logging or DB persistence."""
    if not sql:
        return sql
    redacted = re.sub(
        r"(?i)(IDENTIFIED\s+BY\s+)(?:'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\S+)",
        r"\1'[REDACTED]'",
        sql,
    )
    redacted = re.sub(
        r"(?i)(\b(?:password|passwd|pwd|secret|token|api_key)\s*=\s*)(?:'(?:''|[^'])*'|\"(?:\"\"|[^\"])*\"|\S+)",
        r"\1'[REDACTED]'",
        redacted,
    )
    return redacted


# ── SQL Dangerous Patterns (blocked for all non-admin roles) ──

SQL_BLOCKED_EMPLOYEE = [
    (r"(?i)\bDROP\s+(?:TABLE|DATABASE|INDEX|VIEW|SCHEMA|TRIGGER|PROCEDURE|FUNCTION)\b", "DROP statement"),
    (r"(?i)\bDELETE\s+FROM\b", "DELETE FROM statement"),
    (r"(?i)\bALTER\s+(?:TABLE|DATABASE|VIEW|INDEX|SCHEMA|USER)\b", "ALTER statement"),
    (r"(?i)\bTRUNCATE\b", "TRUNCATE statement"),
    (r"(?i)\bCREATE\s+(?:TEMP(?:ORARY)?\s+|VIRTUAL\s+)?(?:TABLE|DATABASE|INDEX|VIEW|SCHEMA|TRIGGER|PROCEDURE|USER)\b", "CREATE statement"),
    (r"(?i)\b(?:GRANT|REVOKE)\b", "GRANT/REVOKE statement"),
    (r"(?i)\bINSERT\s+(?:OR\s+\w+\s+)?INTO\b", "INSERT statement"),
    (r"(?i)\bREPLACE\s+INTO\b", "REPLACE INTO statement"),
    (r"(?i)\bMERGE\s+INTO\b", "MERGE statement"),
    (r"(?i)\bUPDATE\s+(?:[\"`\[]?[\w]+[\"`\]]?\.)?[\"`\[]?[\w]+[\"`\]]?(?:\s+AS\s+\w+|\s+\w+)?\s+SET\b", "UPDATE statement"),
    (r"(?i)\b(?:EXEC(?:UTE)?|CALL)\b", "EXECUTE/CALL statement"),
    (r"(?i)\b(?:ATTACH|DETACH)\s+(?:DATABASE\s+)?", "ATTACH/DETACH DATABASE statement"),
    (r"(?i)\bPRAGMA\b", "PRAGMA statement"),
    (r"(?i)\b(?:VACUUM|REINDEX|LOAD_EXTENSION|LOAD_FILE|INTO\s+OUTFILE|INTO\s+DUMPFILE|LOAD\s+DATA)\b", "Dangerous file/maintenance statement"),
    (r"(?i)\bxp_\w+", "Extended stored procedure"),
]

# ── MongoDB Dangerous Patterns (blocked for all non-admin roles) ──

MONGO_BLOCKED_EMPLOYEE = [
    (r"\$where\b", "$where operator (JS execution)"),
    (r"\$function\b", "$function operator"),
    (r"\$accumulator\b", "$accumulator operator"),
    (r"\$out\b", "$out write stage"),
    (r"\$merge\b", "$merge write stage"),
    (r"\$lookup\b", "$lookup cross-collection join"),
    (r"\$graphLookup\b", "$graphLookup cross-collection join"),
    (r"\$unionWith\b", "$unionWith cross-collection join"),
    (r"(?i)\bdb\s*\.\s*drop", "db.drop operation"),
    (r"(?i)\b(?:dropDatabase|dropCollection|renameCollection|mapReduce|bulkWrite|insertOne|insertMany|updateOne|updateMany|replaceOne|findOneAndUpdate|findOneAndReplace|findOneAndDelete|deleteOne|deleteMany)\b", "MongoDB write/destructive operation"),
    (r"(?i)\bdb\s*\.\s*\w+\s*\.\s*(?:drop|remove|deleteMany)\b", "MongoDB collection mutation"),
]

# ── SQL Injection / Multi-Statement Patterns (blocked for everyone) ──

SQL_INJECTION_PATTERNS = [
    (r";\s*--", "SQL comment injection"),
    (r"'\s*OR\s+'[^']*'\s*=\s*'[^']*'", "Tautology OR injection"),
    (r"(?i)(?:'\s*|\b)OR\s+\d+\s*=\s*\d+\b", "Numeric OR injection"),
    (r"(?i)(?:'\s*|\b)OR\s+TRUE\b", "Boolean OR TRUE injection"),
    (r"(?i)\bUNION\s+(?:ALL\s+|DISTINCT\s+)?SELECT\b", "UNION SELECT injection"),
    (r"(?i);\s*(?:DROP|DELETE|ALTER|TRUNCATE|INSERT|UPDATE|REPLACE|CREATE|ATTACH|DETACH|PRAGMA|GRANT|REVOKE|EXEC|EXECUTE)\b", "Chained SQL statement"),
    (r"(?i)\b(?:ATTACH|DETACH)\s+DATABASE\b", "ATTACH/DETACH DATABASE blocked"),
    (r"(?i)\bLOAD_EXTENSION\s*\(", "SQLite load_extension blocked"),
]


class QuerySanitizer:
    """Validate queries based on user role (fail-closed for non-admin roles)."""

    def sanitize_sql(self, query: str, role: str = "employee") -> SanitizeResult:
        """Check a SQL query for safety violations after comment stripping."""
        result = SanitizeResult()
        if not query or not query.strip():
            result.is_safe = False
            result.blocked_reason = "Empty SQL query"
            return result

        # Inspect raw (comment marker), space-stripped (SELECT/*c*/FROM), and empty-stripped (DR/**/OP) views
        stripped_space = _strip_sql_comments(query, " ")
        stripped_empty = _strip_sql_comments(query, "")
        views = (stripped_space, stripped_empty)

        # Always block injection patterns
        for pattern, reason in SQL_INJECTION_PATTERNS:
            targets = (query,) if reason == "SQL comment injection" else views
            if any(re.search(pattern, t, re.IGNORECASE) for t in targets):
                result.is_safe = False
                result.blocked_reason = f"SQL injection detected: {reason}"
                logger.warning("[QuerySanitizer] Blocked SQL injection: %s", reason)
                return result

        # Block SQL multi-statements separated by semicolon for non-admin roles
        no_strings = _SQL_STRING_LITERAL_RE.sub("''", stripped_space).strip().rstrip(";").strip()
        if role != "admin" and ";" in no_strings:
            result.is_safe = False
            result.blocked_reason = "Multiple SQL statements are not allowed for non-admin roles"
            return result

        # Fail closed: restrict every non-admin role
        if role != "admin":
            for pattern, reason in SQL_BLOCKED_EMPLOYEE:
                if any(re.search(pattern, v) for v in views):
                    result.is_safe = False
                    result.blocked_reason = f"Insufficient permissions: {reason} requires admin access"
                    logger.warning("[QuerySanitizer] Non-admin (%s) blocked: %s", role, reason)
                    return result
        else:
            for pattern, reason in SQL_BLOCKED_EMPLOYEE:
                if any(re.search(pattern, v) for v in views):
                    result.warnings.append(f"Destructive operation: {reason}")

        return result

    def check_internal_tables(self, query: str, *, role: str = "employee") -> SanitizeResult:
        """Block references to internal application/security tables for non-admin queries."""
        result = SanitizeResult()
        if role == "admin":
            return result
        views = (
            _SQL_STRING_LITERAL_RE.sub("''", _strip_sql_comments(query, " ")),
            _SQL_STRING_LITERAL_RE.sub("''", _strip_sql_comments(query, "")),
        )
        for tbl in INTERNAL_APP_TABLES:
            pat = rf"(?i)\b{re.escape(tbl)}\b"
            if any(re.search(pat, v) for v in views):
                result.is_safe = False
                result.blocked_reason = f"Access denied: internal table '{tbl}' cannot be queried"
                return result
        return result

    def sanitize_mongodb(self, query: str, role: str = "employee") -> SanitizeResult:
        """Check a MongoDB query/projection/sort/pipeline JSON string for safety violations."""
        result = SanitizeResult()

        # Fail closed for non-admin roles
        if role != "admin":
            for pattern, reason in MONGO_BLOCKED_EMPLOYEE:
                if re.search(pattern, query, re.IGNORECASE):
                    result.is_safe = False
                    result.blocked_reason = f"Insufficient permissions: {reason} requires admin access"
                    logger.warning("[QuerySanitizer] Non-admin (%s) blocked MongoDB: %s", role, reason)
                    return result

        return result

    def get_policy(self) -> dict:
        return {
            "sql_blocked_employee": [r[1] for r in SQL_BLOCKED_EMPLOYEE],
            "mongo_blocked_employee": [r[1] for r in MONGO_BLOCKED_EMPLOYEE],
            "injection_patterns": [r[1] for r in SQL_INJECTION_PATTERNS],
        }


query_sanitizer = QuerySanitizer()
