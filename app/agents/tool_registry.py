"""
Agent Tool Registry — declarative metadata and security policies for all EurekaX tools.
"""

from dataclasses import asdict, dataclass
from typing import Optional


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification for a callable agent tool."""

    name: str
    description: str
    input_schema: dict
    output_schema: dict
    required_permission: str
    risk_level: str  # "low" | "medium" | "high"
    timeout_seconds: int
    side_effects: list[str]
    requires_approval: bool
    audit_required: bool

    def to_dict(self) -> dict:
        return asdict(self)


TOOL_REGISTRY: dict[str, ToolSpec] = {
    "search_documents": ToolSpec(
        name="search_documents",
        description="Perform ACL-filtered hybrid vector search over indexed documents in Qdrant.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "top_k": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                "user_id": {"type": ["string", "null"]},
                "user_role": {"type": "string", "default": "employee"},
                "tenant_id": {"type": "string", "default": "default"},
            },
            "required": ["query"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "count": {"type": "integer"},
                "results": {"type": "array", "items": {"type": "object"}},
            },
        },
        required_permission="rag:read",
        risk_level="low",
        timeout_seconds=30,
        side_effects=[],
        requires_approval=False,
        audit_required=False,
    ),
    "read_file": ToolSpec(
        name="read_file",
        description="Read text content of a file strictly within workspace/ or uploads/.",
        input_schema={
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "workspace_dir": {"type": "string", "default": "workspace"},
            },
            "required": ["file_path"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "size_bytes": {"type": "integer"},
            },
        },
        required_permission="files:read",
        risk_level="low",
        timeout_seconds=15,
        side_effects=[],
        requires_approval=False,
        audit_required=False,
    ),
    "write_file": ToolSpec(
        name="write_file",
        description="Write text content to a relative path inside the workspace directory.",
        input_schema={
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
                "content": {"type": "string"},
                "workspace_dir": {"type": "string", "default": "workspace"},
            },
            "required": ["file_path", "content"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "path": {"type": "string"},
                "size_bytes": {"type": "integer"},
            },
        },
        required_permission="files:write",
        risk_level="medium",
        timeout_seconds=15,
        side_effects=["filesystem_write"],
        requires_approval=True,
        audit_required=True,
    ),
    "list_files": ToolSpec(
        name="list_files",
        description="List files and subdirectories inside workspace/ or uploads/.",
        input_schema={
            "type": "object",
            "properties": {
                "directory": {"type": "string", "default": "."},
                "workspace_dir": {"type": "string", "default": "workspace"},
            },
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "path": {"type": "string"},
                "entries": {"type": "array", "items": {"type": "object"}},
                "count": {"type": "integer"},
            },
        },
        required_permission="files:read",
        risk_level="low",
        timeout_seconds=15,
        side_effects=[],
        requires_approval=False,
        audit_required=False,
    ),
    "analyze_data": ToolSpec(
        name="analyze_data",
        description="Load a CSV, JSON, or Excel file and compute descriptive statistics.",
        input_schema={
            "type": "object",
            "properties": {
                "file_path": {"type": "string"},
            },
            "required": ["file_path"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "filename": {"type": "string"},
                "rows": {"type": "integer"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "dtypes": {"type": "object"},
                "stats": {"type": "object"},
                "sample": {"type": "array", "items": {"type": "object"}},
                "missing_values": {"type": "object"},
            },
        },
        required_permission="data:read",
        risk_level="low",
        timeout_seconds=60,
        side_effects=[],
        requires_approval=False,
        audit_required=False,
    ),
    "execute_python": ToolSpec(
        name="execute_python",
        description="Run Python code inside an isolated Docker sandbox (with stripped-env subprocess fallback).",
        input_schema={
            "type": "object",
            "properties": {
                "code": {"type": "string"},
                "timeout": {"type": "integer", "default": 120, "minimum": 1, "maximum": 300},
                "sandbox_dir": {"type": "string", "default": "sandbox"},
            },
            "required": ["code"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "stdout": {"type": "string"},
                "stderr": {"type": "string"},
                "exit_code": {"type": "integer"},
                "execution_time_ms": {"type": "number"},
                "sandbox": {"type": "string"},
            },
        },
        required_permission="code:execute",
        risk_level="high",
        timeout_seconds=120,
        side_effects=["code_execution", "temp_file_write"],
        requires_approval=True,
        audit_required=True,
    ),
    "extract_image_text": ToolSpec(
        name="extract_image_text",
        description="Extract text from an allowed image file using PaddleOCR with Tesseract fallback.",
        input_schema={
            "type": "object",
            "properties": {
                "image_path": {"type": "string"},
            },
            "required": ["image_path"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "path": {"type": "string"},
                "width": {"type": "integer"},
                "height": {"type": "integer"},
                "mode": {"type": "string"},
                "text": {"type": "string"},
                "ocr_used": {"type": "boolean"},
                "ocr_engine": {"type": "string"},
            },
        },
        required_permission="vision:read",
        risk_level="low",
        timeout_seconds=60,
        side_effects=[],
        requires_approval=False,
        audit_required=False,
    ),
    "query_databricks": ToolSpec(
        name="query_databricks",
        description="Execute a SQL query against a configured Databricks Delta Lake SQL warehouse.",
        input_schema={
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "catalog": {"type": ["string", "null"]},
                "schema": {"type": ["string", "null"]},
            },
            "required": ["sql"],
        },
        output_schema={
            "type": "object",
            "properties": {
                "success": {"type": "boolean"},
                "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "object"}},
                "row_count": {"type": "integer"},
            },
        },
        required_permission="databricks:query",
        risk_level="medium",
        timeout_seconds=60,
        side_effects=["external_network"],
        requires_approval=False,
        audit_required=True,
    ),
    "execute_catalog_query": ToolSpec(
        name="execute_catalog_query",
        description="Validate via query_sanitizer and execute a SQL query against the configured catalog database.",
        input_schema={
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "user_role": {"type": "string", "default": "employee"},
                "user_id": {"type": ["string", "null"]},
            },
            "required": ["sql"],
        },
        output_schema={
            "type": "string",
            "description": "JSON-serialized rows (capped at 50) or error/block message.",
        },
        required_permission="catalog:query",
        risk_level="medium",
        timeout_seconds=30,
        side_effects=["database_read"],
        requires_approval=False,
        audit_required=True,
    ),
}


def get_tool(name: str) -> Optional[ToolSpec]:
    """Look up a tool specification by name."""
    return TOOL_REGISTRY.get(name)


def list_tools() -> list[dict]:
    """Return all registered tool specifications as JSON-serializable dicts."""
    return [spec.to_dict() for spec in TOOL_REGISTRY.values()]
