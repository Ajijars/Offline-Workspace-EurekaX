"""
Notebook Service — cell-based notebook management.

Notebooks are stored as JSON files in workspace/notebooks/.
Each notebook contains ordered cells (markdown, python, sql, mongodb).
Supports version history via snapshot files.
"""

import json
import logging
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from app.config import get_settings

logger = logging.getLogger(__name__)

_NOTEBOOK_ID_RE = re.compile(r"^[a-f0-9]{12}$")
_VERSION_ID_RE = re.compile(r"^\d{8}_\d{6}_\d{6}$")


def _validate_notebook_id(notebook_id: str) -> str:
    """Validate notebook_id format to prevent path traversal."""
    if not _NOTEBOOK_ID_RE.fullmatch(notebook_id or ""):
        raise ValueError("Invalid notebook ID format")
    return notebook_id


def _validate_version_id(version_id: str) -> str:
    """Validate version_id strictly against YYYYMMDD_HHMMSS_ffffff format."""
    if not _VERSION_ID_RE.fullmatch(version_id or ""):
        raise ValueError("Invalid version ID format")
    return version_id


def _notebooks_dir() -> Path:
    settings = get_settings()
    d = Path(settings.WORKSPACE_DIR) / "notebooks"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _versions_dir(notebook_id: str) -> Path:
    _validate_notebook_id(notebook_id)
    d = _notebooks_dir() / f".versions_{notebook_id}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _new_cell(cell_type: str = "markdown", source: str = "") -> dict:
    return {
        "id": uuid.uuid4().hex[:8],
        "type": cell_type,
        "source": source,
        "output": "",
        "status": "idle",
    }


class NotebookService:
    """CRUD for cell-based notebooks."""

    def create(self, *, name: str, created_by: Optional[str] = None) -> dict:
        nb_id = uuid.uuid4().hex[:12]
        notebook = {
            "id": nb_id,
            "name": name,
            "created_by": created_by,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "cells": [_new_cell("markdown", f"# {name}\n\nStart writing here...")],
        }
        path = _notebooks_dir() / f"{nb_id}.json"
        path.write_text(json.dumps(notebook, indent=2), encoding="utf-8")
        logger.info("[Notebook] Created %s: %s", nb_id, name)
        return notebook

    def list_all(self) -> list[dict]:
        notebooks = []
        for path in sorted(_notebooks_dir().glob("*.json")):
            try:
                nb = json.loads(path.read_text(encoding="utf-8"))
                notebooks.append({
                    "id": nb["id"],
                    "name": nb["name"],
                    "created_by": nb.get("created_by"),
                    "created_at": nb.get("created_at", ""),
                    "updated_at": nb.get("updated_at", ""),
                    "cell_count": len(nb.get("cells", [])),
                })
            except Exception:
                continue
        return notebooks

    def get(self, notebook_id: str) -> Optional[dict]:
        try:
            _validate_notebook_id(notebook_id)
        except ValueError:
            return None
        path = _notebooks_dir() / f"{notebook_id}.json"
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))

    def update(self, notebook_id: str, data: dict, save_version: bool = True) -> Optional[dict]:
        try:
            _validate_notebook_id(notebook_id)
        except ValueError:
            return None
        path = _notebooks_dir() / f"{notebook_id}.json"
        if not path.exists():
            return None

        nb = json.loads(path.read_text(encoding="utf-8"))

        # Save version snapshot before explicit content updates
        if save_version:
            self._save_version(notebook_id, nb)

        if "name" in data:
            nb["name"] = data["name"]
        if "cells" in data:
            nb["cells"] = data["cells"]
        nb["updated_at"] = datetime.now(timezone.utc).isoformat()

        path.write_text(json.dumps(nb, indent=2), encoding="utf-8")
        return nb

    def delete(self, notebook_id: str) -> bool:
        try:
            _validate_notebook_id(notebook_id)
        except ValueError:
            return False
        path = _notebooks_dir() / f"{notebook_id}.json"
        if not path.exists():
            return False
        # Also remove version snapshots directory so delete leaves no orphaned files on disk
        vdir = _notebooks_dir() / f".versions_{notebook_id}"
        if vdir.exists():
            import shutil
            shutil.rmtree(vdir, ignore_errors=True)
        path.unlink()
        return True

    def add_cell(self, notebook_id: str, cell_type: str = "python", after_cell_id: Optional[str] = None) -> Optional[dict]:
        nb = self.get(notebook_id)
        if not nb:
            return None

        cell = _new_cell(cell_type)
        cells = nb.get("cells", [])

        if after_cell_id:
            idx = next((i for i, c in enumerate(cells) if c["id"] == after_cell_id), len(cells))
            cells.insert(idx + 1, cell)
        else:
            cells.append(cell)

        nb["cells"] = cells
        self.update(notebook_id, nb)
        return cell

    async def run_cell(
        self, notebook_id: str, cell_id: str, user_role: str = "employee", user_id: Optional[str] = None,
    ) -> Optional[dict]:
        """Execute a cell and return the updated cell with output."""
        nb = self.get(notebook_id)
        if not nb:
            return None

        cell = next((c for c in nb["cells"] if c["id"] == cell_id), None)
        if not cell:
            return None

        cell["status"] = "running"
        start = time.monotonic()

        try:
            if cell["type"] == "python":
                from app.agents.tools import execute_python
                result = await execute_python(
                    cell["source"],
                    user_id=user_id,
                    user_role=user_role,
                )
                stdout = result.get("stdout", "") or ""
                stderr = result.get("stderr", "") or result.get("error", "") or ""
                cell["output"] = (stdout + ("\n" + stderr if stderr else "")).strip()
                cell["status"] = "success" if result.get("success") else "error"

            elif cell["type"] == "sql":
                from app.security.query_sanitizer import query_sanitizer
                check = query_sanitizer.sanitize_sql(cell["source"], role=user_role)
                int_check = query_sanitizer.check_internal_tables(cell["source"], role=user_role)
                if not check.is_safe:
                    cell["output"] = f"Blocked: {check.blocked_reason}"
                    cell["status"] = "error"
                elif not int_check.is_safe:
                    cell["output"] = f"Blocked: {int_check.blocked_reason}"
                    cell["status"] = "error"
                else:
                    from app.db.database import async_session
                    from app.services.catalog_service import catalog_service
                    from app.services.sql_service import sql_service
                    from app.db.models import Permission
                    from app.security.guardrails import guardrails
                    from sqlalchemy import select as _select
                    async with async_session() as db:
                        if user_role != "admin":
                            entries = await catalog_service.list_entries(db)
                            perm_res = await db.execute(
                                _select(Permission.resource_id).where(
                                    Permission.user_id == user_id,
                                    Permission.resource_type == "catalog_entry",
                                )
                            )
                            permitted_ids = {int(r[0]) for r in perm_res.all() if str(r[0]).isdigit()}
                            for entry in entries:
                                if entry["id"] not in permitted_ids and re.search(rf"\b{re.escape(entry['table_name'])}\b", cell["source"], re.IGNORECASE):
                                    cell["output"] = f"Blocked: unauthorized dataset '{entry['table_name']}'"
                                    cell["status"] = "error"
                                    break
                        if cell["status"] != "error":
                            result = await sql_service.execute(
                                db, sql=cell["source"], user_id=user_id,
                                user_role=user_role, enforce_read_only=(user_role != "admin"),
                            )
                            if result["success"]:
                                raw_json = json.dumps(result["rows"][:20], indent=2, default=str)
                                scan = guardrails.scan_output(raw_json, role=user_role)
                                cell["output"] = scan.sanitized_text if scan.sanitized_text is not None else raw_json
                                cell["status"] = "success"
                            else:
                                cell["output"] = result.get("error", "Query failed")
                                cell["status"] = "error"

            elif cell["type"] == "markdown":
                cell["output"] = cell["source"]
                cell["status"] = "success"

            else:
                cell["output"] = f"Unsupported cell type: {cell['type']}"
                cell["status"] = "error"

        except Exception as e:
            cell["output"] = f"Error: {e}"
            cell["status"] = "error"

        elapsed_ms = int((time.monotonic() - start) * 1000)
        cell["duration_ms"] = elapsed_ms

        # Persist only this cell's output/status/duration on the latest notebook state
        # so concurrent edits to other cells are not overwritten.
        latest = self.get(notebook_id)
        if latest:
            for c in latest.get("cells", []):
                if c.get("id") == cell_id:
                    c["output"] = cell["output"]
                    c["status"] = cell["status"]
                    c["duration_ms"] = elapsed_ms
                    break
            self.update(notebook_id, latest, save_version=False)
        else:
            self.update(notebook_id, nb, save_version=False)
        return cell

    def get_versions(self, notebook_id: str) -> list[dict]:
        try:
            vdir = _versions_dir(notebook_id)
        except ValueError:
            return []
        versions = []
        for path in sorted(vdir.glob("*.json"), reverse=True):
            try:
                v = json.loads(path.read_text(encoding="utf-8"))
                versions.append({
                    "version_id": path.stem,
                    "saved_at": v.get("_version_saved_at", ""),
                    "cell_count": len(v.get("cells", [])),
                })
            except Exception:
                continue
        return versions[:20]

    def restore_version(self, notebook_id: str, version_id: str) -> Optional[dict]:
        """Restore a notebook from a validated version snapshot, saving current state first."""
        _validate_notebook_id(notebook_id)
        _validate_version_id(version_id)

        nb_path = (_notebooks_dir() / f"{notebook_id}.json").resolve()
        if not nb_path.exists():
            return None

        vdir = _versions_dir(notebook_id).resolve()
        vpath = (vdir / f"{version_id}.json").resolve()
        vpath.relative_to(vdir)
        if not vpath.exists() or not vpath.is_file():
            return None

        current_nb = json.loads(nb_path.read_text(encoding="utf-8"))
        snapshot = json.loads(vpath.read_text(encoding="utf-8"))

        # Preserve current state before restoring
        self._save_version(notebook_id, current_nb)

        restored = {
            "id": notebook_id,
            "name": snapshot.get("name", current_nb.get("name", "")),
            "created_by": current_nb.get("created_by"),
            "created_at": current_nb.get("created_at", snapshot.get("created_at", "")),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "cells": snapshot.get("cells", []),
        }
        nb_path.write_text(json.dumps(restored, indent=2), encoding="utf-8")
        return restored

    def _save_version(self, notebook_id: str, nb: dict) -> None:
        vdir = _versions_dir(notebook_id)
        now = datetime.now(timezone.utc)
        ts = now.strftime("%Y%m%d_%H%M%S_%f")
        path = vdir / f"{ts}.json"
        while path.exists():
            now += timedelta(microseconds=1)
            ts = now.strftime("%Y%m%d_%H%M%S_%f")
            path = vdir / f"{ts}.json"
        snapshot = {**nb, "_version_saved_at": now.isoformat()}
        path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        # Keep only the most recent 20 snapshots
        old_files = sorted(vdir.glob("*.json"), reverse=True)[20:]
        for old in old_files:
            old.unlink(missing_ok=True)


notebook_service = NotebookService()
