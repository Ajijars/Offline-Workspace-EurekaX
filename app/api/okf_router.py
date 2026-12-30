"""
OKF API Router — Open Knowledge Format endpoints.

Full CRUD for knowledge packages, nodes, edges, plus
export/import in JSON-LD format and AI enrichment.
"""

import json
import logging
import re
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import User
from app.services.okf_service import okf_service
from app.services.audit_service import audit_service

logger = logging.getLogger(__name__)
okf_router = APIRouter(prefix="/api/okf", tags=["Open Knowledge Format"])


# ══════════════════════════════════════════════
# Request/Response Schemas
# ══════════════════════════════════════════════


class PackageCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    author: str = ""
    license: str = "CC-BY-4.0"
    tags: list[str] = []
    is_public: bool = False


class PackageUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    author: Optional[str] = None
    license: Optional[str] = None
    tags: Optional[list[str]] = None
    version: Optional[str] = None
    is_public: Optional[bool] = None


class NodeCreate(BaseModel):
    node_type: str = Field(..., pattern="^(entity|concept|fact|document|event|metric)$")
    label: str = Field(..., min_length=1, max_length=500)
    description: str = ""
    content: str = ""
    properties: dict = {}
    source_url: str = ""
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    position_x: float = 0.0
    position_y: float = 0.0


class NodeUpdate(BaseModel):
    node_type: Optional[str] = None
    label: Optional[str] = None
    description: Optional[str] = None
    content: Optional[str] = None
    properties: Optional[dict] = None
    source_url: Optional[str] = None
    confidence: Optional[float] = None
    position_x: Optional[float] = None
    position_y: Optional[float] = None


class EdgeCreate(BaseModel):
    source_node_id: str
    target_node_id: str
    relationship_type: str = Field(..., pattern="^(is_a|part_of|causes|relates_to|derived_from|depends_on|contradicts|supports|references|contains)$")
    label: str = ""
    weight: float = Field(default=1.0, ge=0.0, le=1.0)
    properties: dict = {}


# ══════════════════════════════════════════════
# Access Control Helpers
# ══════════════════════════════════════════════

_MAX_OKF_IMPORT_BYTES = 10 * 1024 * 1024  # 10 MB


def _validate_source_url(raw_url: str) -> str:
    """Allow only empty strings or http/https URLs (prevents javascript:/data: stored XSS)."""
    url = (raw_url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise HTTPException(status_code=400, detail="source_url must use http:// or https:// scheme")
    return url


def _require_pkg_access(pkg, user: User, *, write: bool = False):
    """Enforce ownership / public / admin access control on OKF packages."""
    if not pkg:
        raise HTTPException(status_code=404, detail="Package not found")
    is_owner = pkg.created_by == user.id
    if user.role == "admin" or is_owner:
        return pkg
    if not write and pkg.is_public:
        return pkg
    raise HTTPException(status_code=403, detail="Not authorized to access this knowledge package")


# ══════════════════════════════════════════════
# Package Endpoints
# ══════════════════════════════════════════════


@okf_router.get("/packages")
async def list_packages(
    search: str = Query("", description="Search by name or description"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List knowledge packages visible to the current user."""
    packages = await okf_service.list_packages(
        db, user_id=user.id, search=search, is_admin=(user.role == "admin")
    )
    return packages


@okf_router.post("/packages")
async def create_package(
    body: PackageCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new knowledge package."""
    pkg = await okf_service.create_package(
        db,
        name=body.name,
        description=body.description,
        author=body.author or user.username,
        license=body.license,
        tags=body.tags,
        is_public=body.is_public,
        created_by=user.id,
    )
    await audit_service.log(db, user_id=user.id, action="okf_package_create", resource_type="okf_package", resource_id=pkg.id, details={"name": body.name})
    return pkg.to_dict()


@okf_router.get("/packages/{package_id}")
async def get_package(
    package_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get a single package with its nodes and edges."""
    pkg = _require_pkg_access(await okf_service.get_package(db, package_id), user, write=False)

    nodes = await okf_service.list_nodes(db, package_id)
    edges = await okf_service.list_edges(db, package_id)

    result = pkg.to_dict()
    result["nodes"] = nodes
    result["edges"] = edges
    return result


@okf_router.put("/packages/{package_id}")
async def update_package(
    package_id: str,
    body: PackageUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update package metadata."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=True)
    updates = body.model_dump(exclude_none=True)
    pkg = await okf_service.update_package(db, package_id, **updates)
    return pkg.to_dict()


@okf_router.delete("/packages/{package_id}")
async def delete_package(
    package_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a package and all its nodes/edges."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=True)
    await okf_service.delete_package(db, package_id)
    await audit_service.log(db, user_id=user.id, action="okf_package_delete", resource_type="okf_package", resource_id=package_id)
    return {"status": "deleted", "id": package_id}


# ══════════════════════════════════════════════
# Node Endpoints
# ══════════════════════════════════════════════


@okf_router.get("/packages/{package_id}/nodes")
async def list_nodes(
    package_id: str,
    node_type: Optional[str] = Query(None, description="Filter by node type"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all nodes in a package."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=False)
    return await okf_service.list_nodes(db, package_id, node_type=node_type)


@okf_router.post("/packages/{package_id}/nodes")
async def create_node(
    package_id: str,
    body: NodeCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add a knowledge node to a package."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=True)
    safe_url = _validate_source_url(body.source_url)

    node = await okf_service.create_node(
        db, package_id=package_id,
        node_type=body.node_type, label=body.label,
        description=body.description, content=body.content,
        properties=body.properties, source_url=safe_url,
        confidence=body.confidence,
        position_x=body.position_x, position_y=body.position_y,
    )
    return node.to_dict()


@okf_router.put("/nodes/{node_id}")
async def update_node(
    node_id: str,
    body: NodeUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Update a knowledge node."""
    existing = await okf_service.get_node(db, node_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Node not found")
    _require_pkg_access(await okf_service.get_package(db, existing.package_id), user, write=True)
    updates = body.model_dump(exclude_none=True)
    if "source_url" in updates:
        updates["source_url"] = _validate_source_url(updates["source_url"])
    node = await okf_service.update_node(db, node_id, **updates)
    return node.to_dict()


@okf_router.delete("/nodes/{node_id}")
async def delete_node(
    node_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete a knowledge node and its connected edges."""
    existing = await okf_service.get_node(db, node_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Node not found")
    _require_pkg_access(await okf_service.get_package(db, existing.package_id), user, write=True)
    await okf_service.delete_node(db, node_id)
    return {"status": "deleted", "id": node_id}


# ══════════════════════════════════════════════
# Edge Endpoints
# ══════════════════════════════════════════════


@okf_router.get("/packages/{package_id}/edges")
async def list_edges(
    package_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List all edges in a package."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=False)
    return await okf_service.list_edges(db, package_id)


@okf_router.post("/packages/{package_id}/edges")
async def create_edge(
    package_id: str,
    body: EdgeCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a relationship between two nodes in the same package."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=True)

    # Verify both nodes exist AND belong to this package
    source = await okf_service.get_node(db, body.source_node_id)
    target = await okf_service.get_node(db, body.target_node_id)
    if not source or not target:
        raise HTTPException(status_code=404, detail="Source or target node not found")
    if source.package_id != package_id or target.package_id != package_id:
        raise HTTPException(status_code=400, detail="Source and target nodes must belong to the same package")

    edge = await okf_service.create_edge(
        db, package_id=package_id,
        source_node_id=body.source_node_id,
        target_node_id=body.target_node_id,
        relationship_type=body.relationship_type,
        label=body.label, weight=body.weight,
        properties=body.properties,
    )
    return edge.to_dict()


@okf_router.delete("/edges/{edge_id}")
async def delete_edge(
    edge_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete an edge."""
    from sqlalchemy import select
    from app.services.okf_service import KnowledgeEdge

    edge_res = await db.execute(select(KnowledgeEdge).where(KnowledgeEdge.id == edge_id))
    edge = edge_res.scalar_one_or_none()
    if not edge:
        raise HTTPException(status_code=404, detail="Edge not found")
    _require_pkg_access(await okf_service.get_package(db, edge.package_id), user, write=True)
    await okf_service.delete_edge(db, edge_id)
    return {"status": "deleted", "id": edge_id}


# ══════════════════════════════════════════════
# Export / Import
# ══════════════════════════════════════════════


@okf_router.get("/packages/{package_id}/export")
async def export_package(
    package_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Export a package as OKF JSON-LD."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=False)
    data = await okf_service.export_package(db, package_id)
    await audit_service.log(db, user_id=user.id, action="okf_export", resource_type="okf_package", resource_id=package_id)
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "", package_id) or "package"
    return JSONResponse(content=data, headers={
        "Content-Disposition": f'attachment; filename="okf_{safe_id}.json"'
    })


@okf_router.post("/import")
async def import_package(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import a package from OKF JSON-LD file."""
    if not file.filename or not file.filename.endswith(".json"):
        raise HTTPException(status_code=400, detail="Only .json files are accepted")

    content = await file.read(_MAX_OKF_IMPORT_BYTES + 1)
    if len(content) > _MAX_OKF_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Import file too large (max 10 MB)")

    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON file")

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="JSON root must be an object")

    pkg = await okf_service.import_package(db, data, created_by=user.id)
    await audit_service.log(db, user_id=user.id, action="okf_import", resource_type="okf_package", resource_id=pkg.id, details={"name": pkg.name})
    return pkg.to_dict()


# ══════════════════════════════════════════════
# AI Enrichment
# ══════════════════════════════════════════════


@okf_router.post("/packages/{package_id}/enrich")
async def enrich_package(
    package_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Use AI to suggest new nodes and relationships."""
    _require_pkg_access(await okf_service.get_package(db, package_id), user, write=True)

    from app.services.llm_service import ollama_service
    suggestions = await okf_service.enrich_with_ai(db, package_id, ollama_service)
    return suggestions


# ══════════════════════════════════════════════
# Statistics
# ══════════════════════════════════════════════


@okf_router.get("/stats")
async def get_stats(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get OKF system statistics."""
    return await okf_service.get_stats(db, user_id=user.id, is_admin=(user.role == "admin"))
