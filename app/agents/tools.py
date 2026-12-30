"""
Agent Tools – callable functions available to all specialized agents.

Available tools:
    search_documents   – RAG vector search via Qdrant
    read_file          – Read text content of a local file
    write_file         – Write text content to a local file
    list_files         – List files in a directory
    analyze_data       – Load CSV/JSON/Excel and return summary statistics
    execute_python     – Run Python code in Docker sandbox (falls back to subprocess)
    extract_image_text – OCR text extraction using PaddleOCR (falls back to pytesseract)
    query_databricks   – Run SQL against Databricks Delta Lake tables
"""

import asyncio
import json
import logging
import os
import subprocess
import sys
import textwrap
from pathlib import Path

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# RAG Tool
# ──────────────────────────────────────────────

async def search_documents(
    query: str,
    top_k: int = 5,
    *,
    user_id: str | None = None,
    user_role: str = "employee",
    tenant_id: str = "default",
) -> dict:
    """
    Search indexed documents in Qdrant with backend-enforced ACL filtering.
    """
    try:
        from app.services.embedding_service import embedding_service
        from app.services.vector_service import vector_service

        query_vector = embedding_service.embed_query(query)
        sparse_query_vector = embedding_service.embed_sparse_query(query)
        results = await vector_service.search(
            query_vector=query_vector,
            sparse_query_vector=sparse_query_vector,
            top_k=top_k,
            user_id=user_id,
            user_role=user_role,
            tenant_id=tenant_id,
        )

        return {
            "success": True,
            "count": len(results),
            "results": results,
        }
    except Exception as e:
        logger.error(f"[search_documents] Error: {e}")
        return {"success": False, "error": str(e), "results": []}


# ──────────────────────────────────────────────
# File Tools
# ──────────────────────────────────────────────

def _safe_user_segment(user_id: str) -> str:
    """Restrict user_id path segments strictly to safe alphanumeric/hyphen/underscore chars."""
    import re
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", str(user_id or ""))
    if not cleaned:
        raise ValueError("Invalid user identifier for workspace isolation")
    return cleaned


def _safe_path(base_dir: str, relative_path: str) -> Path:
    """Resolve and validate that path stays strictly within base_dir (path traversal & symlink guard)."""
    base = Path(base_dir).resolve()
    target = (base / relative_path).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"Path traversal detected: {relative_path!r}") from exc
    return target


def _user_workspace_root(
    workspace_dir: str = "workspace",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> Path:
    """Return the canonical filesystem root for a user (admin gets workspace_dir; others get isolated subdir)."""
    base = Path(workspace_dir).resolve()
    if user_role == "admin":
        return base
    if not user_id:
        raise ValueError("Authenticated user identity required for filesystem access")
    user_root = (base / "users" / _safe_user_segment(user_id)).resolve()
    user_root.relative_to(base)
    return user_root


def _resolve_allowed_path(
    file_path: str,
    workspace_dir: str = "workspace",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
    allow_shared_uploads: bool = False,
) -> Path:
    """
    Resolve a file path while strictly confining access to the caller's trusted root.
    - Non-admins are restricted strictly to workspace/users/<user_id>/ (cannot read uploads/,
      workspace/notebooks/, or another user's files — prevents bypassing Qdrant ACLs!).
    - Admins may access workspace_dir and uploads/.
    """
    base_ws = Path(workspace_dir).resolve()
    uploads_dir = Path("uploads").resolve()
    if user_role == "admin":
        allowed_roots = [base_ws, uploads_dir]
        default_root = base_ws
    else:
        user_root = _user_workspace_root(workspace_dir, user_id=user_id, user_role=user_role)
        allowed_roots = [user_root]
        if allow_shared_uploads:
            allowed_roots.append(uploads_dir)
        default_root = user_root

    raw = Path(file_path)
    if raw.is_absolute():
        target = raw.resolve()
        for root in allowed_roots:
            try:
                target.relative_to(root)
                return target
            except ValueError:
                continue
        raise ValueError(f"Access denied outside allowed directories: {file_path!r}")
    return _safe_path(str(default_root), file_path)


_MAX_AGENT_WRITE_BYTES = 5 * 1024 * 1024  # 5 MiB


async def read_file(
    file_path: str,
    workspace_dir: str = "workspace",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    Read a file strictly within the caller's authorized workspace root.
    """
    try:
        from app.services.aegis_bridge import aegis_bridge
        if aegis_bridge.enabled:
            auth = aegis_bridge.authorize_tool(
                "read_file", {"path": file_path}, agent_id="file_agent",
                session_id=f"tool:{user_id or 'system'}", user_id=user_id or "system", user_role=user_role,
            )
            if auth.get("decision") != "ALLOW":
                return {"success": False, "error": auth.get("reason") or "Blocked by AEGIS", "blocked_by": "aegis"}

        path = _resolve_allowed_path(
            file_path, workspace_dir=workspace_dir, user_id=user_id, user_role=user_role
        )

        if not path.exists() or not path.is_file():
            return {"success": False, "error": f"File not found: {file_path}"}

        content = path.read_text(encoding="utf-8", errors="replace")
        return {
            "success": True,
            "path": str(path),
            "content": content[:10_000],  # cap at 10k chars
            "truncated": len(content) > 10_000,
            "size_bytes": path.stat().st_size,
        }
    except Exception as e:
        logger.error(f"[read_file] Error: {e}")
        return {"success": False, "error": str(e)}


async def write_file(
    file_path: str,
    content: str,
    workspace_dir: str = "workspace",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    Write text content to a file strictly within the caller's workspace root.
    Blocks direct overwrites of workspace/notebooks/ and dotfiles (.env, etc.).
    """
    try:
        from app.services.aegis_bridge import aegis_bridge
        if aegis_bridge.enabled:
            auth = aegis_bridge.authorize_tool(
                "write_file", {"path": file_path, "size": len(content)}, agent_id="file_agent",
                session_id=f"tool:{user_id or 'system'}", user_id=user_id or "system", user_role=user_role,
            )
            if auth.get("decision") != "ALLOW":
                return {"success": False, "error": auth.get("reason") or "Blocked by AEGIS", "blocked_by": "aegis"}

        encoded = content.encode("utf-8")
        if len(encoded) > _MAX_AGENT_WRITE_BYTES:
            return {"success": False, "error": f"Content exceeds max allowed size ({_MAX_AGENT_WRITE_BYTES} bytes)"}

        root = _user_workspace_root(workspace_dir, user_id=user_id, user_role=user_role)
        path = _safe_path(str(root), file_path)

        # Prevent overwriting notebook JSON files or hidden config/dotfiles via file agent
        nb_dir = (Path(workspace_dir).resolve() / "notebooks")
        try:
            path.relative_to(nb_dir)
            return {"success": False, "error": "Direct write access to notebooks directory is denied"}
        except ValueError:
            pass
        if path.name.startswith("."):
            return {"success": False, "error": "Writing hidden/dotfiles is denied"}

        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(encoded)
        return {"success": True, "path": str(path), "size_bytes": len(encoded)}
    except Exception as e:
        logger.error(f"[write_file] Error: {e}")
        return {"success": False, "error": str(e)}


async def list_files(
    directory: str = ".",
    workspace_dir: str = "workspace",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    List files and directories strictly within the caller's authorized root.
    Non-admins cannot list shared uploads/ or other users' folders.
    """
    try:
        if directory in ("uploads", "./uploads"):
            if user_role != "admin":
                return {"success": False, "error": "Access denied: listing shared uploads requires admin access"}
            path = Path("uploads").resolve()
        else:
            root = _user_workspace_root(workspace_dir, user_id=user_id, user_role=user_role)
            path = _safe_path(str(root), directory)

        if not path.exists():
            return {"success": False, "error": f"Directory not found: {directory}"}

        entries = []
        for item in sorted(path.iterdir()):
            entry = {
                "name": item.name,
                "type": "directory" if item.is_dir() else "file",
            }
            if item.is_file():
                entry["size_bytes"] = item.stat().st_size
            entries.append(entry)

        return {"success": True, "path": str(path), "entries": entries, "count": len(entries)}
    except Exception as e:
        logger.error(f"[list_files] Error: {e}")
        return {"success": False, "error": str(e)}


# ──────────────────────────────────────────────
# Data Analysis Tool
# ──────────────────────────────────────────────

async def analyze_data(
    file_path: str,
    *,
    workspace_dir: str = "workspace",
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    Load a CSV, JSON, or Excel file strictly within the caller's authorized path.
    """
    try:
        import pandas as pd

        path = _resolve_allowed_path(
            file_path, workspace_dir=workspace_dir, user_id=user_id, user_role=user_role
        )
        if not path.exists():
            if user_role == "admin":
                alt = _safe_path("uploads", Path(file_path).name)
                if alt.exists():
                    path = alt
                else:
                    return {"success": False, "error": f"File not found: {file_path}"}
            else:
                return {"success": False, "error": f"File not found: {file_path}"}

        suffix = path.suffix.lower()

        if suffix == ".csv":
            df = await asyncio.to_thread(pd.read_csv, path)
        elif suffix in (".xls", ".xlsx"):
            df = await asyncio.to_thread(pd.read_excel, path)
        elif suffix == ".json":
            df = await asyncio.to_thread(pd.read_json, path)
        else:
            return {"success": False, "error": f"Unsupported format: {suffix}"}

        stats = df.describe(include="all").to_dict()
        # Convert numpy types to Python natives for JSON serialisation
        def _clean(v):
            try:
                import numpy as np
                if isinstance(v, (np.integer,)): return int(v)
                if isinstance(v, (np.floating,)): return float(v)
                if isinstance(v, float) and (v != v): return None  # NaN
            except ImportError:
                pass
            return v

        stats_clean = {
            col: {k: _clean(val) for k, val in col_stats.items()}
            for col, col_stats in stats.items()
        }

        return {
            "success": True,
            "filename": path.name,
            "rows": len(df),
            "columns": list(df.columns),
            "dtypes": {c: str(t) for c, t in df.dtypes.items()},
            "stats": stats_clean,
            "sample": df.head(5).to_dict(orient="records"),
            "missing_values": df.isnull().sum().to_dict(),
        }
    except Exception as e:
        logger.error(f"[analyze_data] Error: {e}")
        return {"success": False, "error": str(e)}


# ──────────────────────────────────────────────
# Python Sandbox Tool
# ──────────────────────────────────────────────

_MAX_EXEC_STDOUT_BYTES = 64 * 1024
_MAX_EXEC_STDERR_BYTES = 32 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _run_bounded_subprocess(
    cmd: list[str],
    *,
    timeout: int,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    max_stdout: int = _MAX_EXEC_STDOUT_BYTES,
    max_stderr: int = _MAX_EXEC_STDERR_BYTES,
) -> dict:
    """
    Execute a subprocess with bounded streaming stdout/stderr capture so runaway
    child output cannot OOM the FastAPI server. Kills the child on timeout or cap.
    """
    import threading

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        env=env,
    )
    out_buf = bytearray()
    err_buf = bytearray()
    flags = {"out_trunc": False, "err_trunc": False, "cap_exceeded": False}

    def _drain(pipe, buf: bytearray, limit: int, trunc_key: str):
        try:
            while True:
                chunk = pipe.read(4096)
                if not chunk:
                    break
                remaining = limit - len(buf)
                if remaining > 0:
                    buf.extend(chunk[:remaining])
                if len(chunk) > remaining:
                    flags[trunc_key] = True
                    flags["cap_exceeded"] = True
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    break
        except Exception:
            pass
        finally:
            try:
                pipe.close()
            except Exception:
                pass

    t_out = threading.Thread(target=_drain, args=(proc.stdout, out_buf, max_stdout, "out_trunc"), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, err_buf, max_stderr, "err_trunc"), daemon=True)
    t_out.start()
    t_err.start()

    timed_out = False
    try:
        exit_code = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            proc.kill()
        except Exception:
            pass
        exit_code = -1
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
    finally:
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        if proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass

    return {
        "returncode": exit_code,
        "stdout": out_buf.decode("utf-8", errors="replace"),
        "stderr": err_buf.decode("utf-8", errors="replace"),
        "timed_out": timed_out,
        "output_truncated": bool(flags["out_trunc"] or flags["err_trunc"]),
        "cap_exceeded": bool(flags["cap_exceeded"]),
    }


async def execute_python(
    code: str,
    timeout: int = 120,
    sandbox_dir: str = "sandbox",
    *,
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    Execute Python code inside an isolated Docker container sandbox.

    Security measures (fail-closed):
    - Runs inside a throwaway python:3.11-slim container with:
      --network none, --read-only, --memory 256m, --cpus 0.5,
      --pids-limit 64, --user 65534:65534, --cap-drop=ALL,
      --security-opt no-new-privileges:true, --rm
    - Mounts ONLY the single temporary script file (read-only), never the shared sandbox dir.
    - Bounded streaming stdout (64 KiB) / stderr (32 KiB) capture prevents OOM DoS.
    - When Docker is unavailable, FAILS CLOSED by default!
      ALLOW_UNSANDBOXED_PYTHON=True is honored ONLY when EUREKAX_ENV == "development"
      AND APP_HOST is a loopback address (127.0.0.1 / localhost / ::1).
    """
    import time
    import uuid
    from app.config import get_settings
    from app.services.aegis_bridge import aegis_bridge

    if aegis_bridge.enabled:
        auth = aegis_bridge.authorize_tool(
            "execute_python", {"code_len": len(code), "timeout": timeout}, agent_id="code_agent",
            session_id=f"tool:{user_id or 'system'}", user_id=user_id or "system", user_role=user_role,
        )
        if auth.get("decision") != "ALLOW":
            return {
                "success": False,
                "error": auth.get("reason") or "Blocked by AEGIS",
                "blocked_by": "aegis",
                "stdout": "",
                "stderr": "",
                "exit_code": -1,
                "execution_time_ms": 0,
            }

    settings = get_settings()
    bounded_timeout = max(1, min(int(timeout), 120))
    base_sandbox = Path(sandbox_dir).resolve()
    if user_id and user_role != "admin":
        sandbox = (base_sandbox / _safe_user_segment(user_id)).resolve()
        sandbox.relative_to(base_sandbox)
    else:
        sandbox = base_sandbox
    sandbox.mkdir(parents=True, exist_ok=True)

    script_name = f"_exec_{uuid.uuid4().hex}.py"
    script_file = (sandbox / script_name).resolve()
    script_file.relative_to(sandbox)
    script_file.write_text(textwrap.dedent(code), encoding="utf-8")

    start = time.monotonic()

    try:
        docker_available = False
        try:
            def check_docker():
                return subprocess.run(
                    ["docker", "version", "--format", "{{.Server.Version}}"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=15,
                )
            check = await asyncio.to_thread(check_docker)
            docker_available = (check.returncode == 0)
        except Exception:
            docker_available = False

        if docker_available:
            logger.info("[execute_python] Using isolated Docker sandbox (user=%s role=%s)", user_id or "system", user_role)
            container_name = f"eurekax-sb-{uuid.uuid4().hex[:16]}"
            try:
                docker_cmd = [
                    "docker", "run", "--rm",
                    "--name", container_name,
                    "--network", "none",
                    "--memory", "256m",
                    "--cpus", "0.5",
                    "--pids-limit", "64",
                    "--user", "65534:65534",
                    "--read-only",
                    "--cap-drop=ALL",
                    "--security-opt", "no-new-privileges:true",
                    "--tmpfs", "/tmp:size=64m",
                    "-v", f"{script_file}:/sandbox/script.py:ro",
                    "--workdir", "/tmp",
                    "python:3.11-slim",
                    "python", "-I", "/sandbox/script.py",
                ]
                res = await asyncio.to_thread(_run_bounded_subprocess, docker_cmd, timeout=bounded_timeout)
                elapsed_ms = round((time.monotonic() - start) * 1000, 2)
                if res["timed_out"]:
                    await asyncio.to_thread(
                        subprocess.run,
                        ["docker", "rm", "-f", container_name],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=10,
                    )
                    return {
                        "success": False,
                        "error": f"Docker execution timed out after {bounded_timeout}s",
                        "stdout": res["stdout"][:5000], "stderr": res["stderr"][:2000], "exit_code": -1,
                        "execution_time_ms": bounded_timeout * 1000,
                        "sandbox": "docker",
                    }
                return {
                    "success": res["returncode"] == 0 and not res["cap_exceeded"],
                    "stdout": res["stdout"][:5000],
                    "stderr": res["stderr"][:2000],
                    "output_truncated": res["output_truncated"],
                    "exit_code": res["returncode"],
                    "execution_time_ms": elapsed_ms,
                    "sandbox": "docker",
                    **({"error": "Execution terminated: output exceeded memory buffer cap."} if res["cap_exceeded"] else {}),
                }
            except Exception as e:
                logger.error("[execute_python] Docker run failed: %s", e)
                return {
                    "success": False,
                    "error": f"Docker sandbox execution failed: {type(e).__name__}",
                    "stdout": "", "stderr": "", "exit_code": -1,
                    "execution_time_ms": round((time.monotonic() - start) * 1000, 2),
                    "sandbox": "docker_error",
                }

        # Fail closed unless operator explicitly opted into unsandboxed dev fallback
        if not settings.ALLOW_UNSANDBOXED_PYTHON:
            logger.warning(
                "[execute_python] AUTHZ_DENY sandbox=unavailable (Docker offline, ALLOW_UNSANDBOXED_PYTHON=False) user=%s role=%s",
                user_id or "unknown", user_role,
            )
            return {
                "success": False,
                "error": (
                    "Python execution blocked: verified Docker sandbox is unavailable. "
                    "Start Docker Desktop to run code safely."
                ),
                "stdout": "",
                "stderr": "",
                "exit_code": -1,
                "execution_time_ms": round((time.monotonic() - start) * 1000, 2),
                "sandbox": "unavailable",
            }

        # Hard environment & bind-host gate: NEVER allow unsandboxed host execution outside local dev
        env_name = (getattr(settings, "EUREKAX_ENV", "development") or "development").strip().lower()
        app_host = (getattr(settings, "APP_HOST", "127.0.0.1") or "127.0.0.1").strip().lower()
        if env_name != "development" or app_host not in _LOOPBACK_HOSTS:
            logger.error(
                "[execute_python] AUTHZ_DENY sandbox=blocked_policy (env=%s host=%s) user=%s role=%s",
                env_name, app_host, user_id or "unknown", user_role,
            )
            return {
                "success": False,
                "error": (
                    "Python execution blocked by policy: ALLOW_UNSANDBOXED_PYTHON is restricted to "
                    "EUREKAX_ENV=development on loopback APP_HOST (127.0.0.1/localhost/::1)."
                ),
                "stdout": "",
                "stderr": "",
                "exit_code": -1,
                "execution_time_ms": round((time.monotonic() - start) * 1000, 2),
                "sandbox": "blocked_policy",
            }

        logger.warning(
            "[execute_python] AUTHZ_ALLOW_DEV ALLOW_UNSANDBOXED_PYTHON=True — local subprocess (NOT OS-isolated!) user=%s role=%s",
            user_id or "unknown", user_role,
        )
        safe_env = {
            k: os.environ[k]
            for k in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "LANG")
            if k in os.environ
        }
        try:
            res = await asyncio.to_thread(
                _run_bounded_subprocess,
                [sys.executable, "-I", str(script_file)],
                timeout=bounded_timeout,
                cwd=str(sandbox),
                env=safe_env,
            )
            elapsed_ms = round((time.monotonic() - start) * 1000, 2)
            if res["timed_out"]:
                return {
                    "success": False,
                    "error": f"Execution timed out after {bounded_timeout}s",
                    "stdout": res["stdout"][:5000], "stderr": res["stderr"][:2000], "exit_code": -1,
                    "execution_time_ms": bounded_timeout * 1000,
                    "sandbox": "subprocess_opt_in",
                }
            return {
                "success": res["returncode"] == 0 and not res["cap_exceeded"],
                "stdout": res["stdout"][:5000],
                "stderr": res["stderr"][:2000],
                "output_truncated": res["output_truncated"],
                "exit_code": res["returncode"],
                "execution_time_ms": elapsed_ms,
                "sandbox": "subprocess_opt_in",
                **({"error": "Execution terminated: output exceeded memory buffer cap."} if res["cap_exceeded"] else {}),
            }
        except Exception as e:
            logger.error("[execute_python] Error: %s", e, exc_info=True)
            return {"success": False, "error": f"{type(e).__name__}: {str(e)}", "exit_code": -1, "sandbox": "subprocess_opt_in"}
    finally:
        script_file.unlink(missing_ok=True)


# ──────────────────────────────────────────────
# Vision / OCR Tool
# ──────────────────────────────────────────────

async def extract_image_text(
    image_path: str,
    *,
    workspace_dir: str = "workspace",
    user_id: str | None = None,
    user_role: str = "employee",
) -> dict:
    """
    Extract text from an image strictly within the caller's authorized path.
    """
    try:
        from PIL import Image

        path = _resolve_allowed_path(
            image_path, workspace_dir=workspace_dir, user_id=user_id, user_role=user_role
        )
        if not path.exists():
            if user_role == "admin":
                alt = _safe_path("uploads", Path(image_path).name)
                if alt.exists():
                    path = alt
                else:
                    return {"success": False, "error": f"Image not found: {image_path}"}
            else:
                return {"success": False, "error": f"Image not found: {image_path}"}

        with Image.open(path) as img:
            width, height = img.size
            mode = img.mode
            ocr_engine = "none"
            text = ""

            # ── 1. Try PaddleOCR ──────────────────────────────────────────
            try:
                from paddleocr import PaddleOCR
                import numpy as np

                paddle_ocr = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
                img_array = np.array(img.convert("RGB"))
                result = await asyncio.to_thread(paddle_ocr.ocr, img_array, cls=True)

                if result and result[0]:
                    lines = []
                    for line in result[0]:
                        if line and len(line) >= 2 and line[1]:
                            word_info = line[1]
                            if isinstance(word_info, (list, tuple)) and len(word_info) > 0:
                                lines.append(str(word_info[0]))
                    text = "\n".join(lines)
                    ocr_engine = "paddleocr"
                else:
                    text = ""
                    ocr_engine = "paddleocr_empty"
            except ImportError:
                logger.info("[extract_image_text] PaddleOCR not installed, trying pytesseract")
            except Exception as paddle_err:
                logger.warning(f"[extract_image_text] PaddleOCR failed: {paddle_err}")

            # ── 2. Fallback: pytesseract ──────────────────────────────────
            if ocr_engine == "none":
                try:
                    import pytesseract
                    from app.config import get_settings
                    settings = get_settings()
                    pytesseract.pytesseract.tesseract_cmd = settings.TESSERACT_CMD
                    text = await asyncio.to_thread(pytesseract.image_to_string, img)
                    ocr_engine = "tesseract"
                except Exception as tess_err:
                    logger.warning(f"[extract_image_text] Tesseract failed: {tess_err}")
                    text = "(OCR unavailable — install PaddleOCR or Tesseract)"
                    ocr_engine = "none"

        return {
            "success": True,
            "path": str(path),
            "width": width,
            "height": height,
            "mode": mode,
            "text": text.strip(),
            "ocr_used": ocr_engine not in ("none",),
            "ocr_engine": ocr_engine,
        }
    except Exception as e:
        logger.error(f"[extract_image_text] Error: {e}")
        return {"success": False, "error": str(e)}


# ──────────────────────────────────────────────
# Databricks / Delta Lake Tool
# ──────────────────────────────────────────────

async def query_databricks(
    sql: str,
    catalog: str = None,
    schema: str = None,
    *,
    user_role: str = "employee",
) -> dict:
    """
    Run a sanitized SQL query against a Databricks Delta Lake warehouse.
    """
    try:
        from app.security.query_sanitizer import query_sanitizer
        check = query_sanitizer.sanitize_sql(sql, role=user_role)
        if not check.is_safe:
            return {"success": False, "configured": True, "error": check.blocked_reason, "rows": [], "columns": []}

        from app.services.databricks_service import databricks_service
        result = await asyncio.to_thread(
            databricks_service.execute_query, sql, catalog=catalog, schema=schema
        )
        return result
    except Exception as e:
        logger.error(f"[query_databricks] Error: {e}")
        return {"success": False, "configured": False, "error": str(e), "rows": [], "columns": []}
