"""
Comprehensive verification tests for EurekaX master backend features & security hardening.

Completely isolated using temporary SQLite DB, temporary Qdrant storage, and temporary
upload/workspace directories — never touches data/eurekax.db or qdrant_data/.

Execute with:
    .\\venv\\Scripts\\python.exe -m unittest tests/test_master_features.py -v
"""

import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from qdrant_client import QdrantClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class _MemoryUploadFile:
    """Async UploadFile stub for isolated DocumentService / RAGService tests."""

    def __init__(self, filename: str, data: bytes):
        self.filename = filename
        self._buf = io.BytesIO(data)
        self.closed = False

    async def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    async def close(self) -> None:
        self.closed = True


class TestMasterBackendFeatures(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp_dir.name)
        db_file = self.root / "master_test.db"
        self.upload_dir = self.root / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.ws_dir = self.root / "workspace"
        self.ws_dir.mkdir(parents=True, exist_ok=True)
        self.qdrant_dir = self.root / "qdrant"

        self.engine = create_async_engine(
            f"sqlite+aiosqlite:///{db_file.as_posix()}",
            connect_args={"check_same_thread": False},
        )
        self.SessionLocal = async_sessionmaker(
            self.engine, class_=AsyncSession, expire_on_commit=False
        )

        from app.db.database import Base, get_db
        import app.db.models  # noqa: F401
        import app.auth.security  # noqa: F401
        import app.services.catalog_service  # noqa: F401
        import app.services.sql_service  # noqa: F401
        import app.services.pipeline_service  # noqa: F401
        import app.services.scheduler_service  # noqa: F401
        import app.security.anomaly_detector  # noqa: F401
        import app.services.okf_service  # noqa: F401
        import app.services.conversation_service  # noqa: F401

        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        import app.main as main_mod
        from app.rate_limit import limiter
        from app.services.document_service import document_service
        from app.services.vector_service import vector_service

        limiter.reset()
        self.app = main_mod.app
        self.settings = main_mod.get_settings()

        # Save original config/service state
        self._orig_ws = self.settings.WORKSPACE_DIR
        self._orig_up_setting = self.settings.UPLOAD_DIR
        self._orig_max_mb = self.settings.MAX_FILE_SIZE_MB
        self._orig_doc_up = document_service.upload_dir
        self._orig_doc_max = document_service.max_file_size
        self._orig_qdrant_client = vector_service._client
        self._orig_qdrant_mode = vector_service._mode
        self._orig_qdrant_col = vector_service.collection_name
        self._orig_qdrant_dim = vector_service.dimension

        self.settings.WORKSPACE_DIR = str(self.ws_dir)
        self.settings.UPLOAD_DIR = str(self.upload_dir)
        self.settings.MAX_FILE_SIZE_MB = 2
        document_service.upload_dir = self.upload_dir
        document_service.max_file_size = 2 * 1024 * 1024

        self.tmp_qdrant = QdrantClient(path=str(self.qdrant_dir))
        vector_service._client = self.tmp_qdrant
        vector_service._mode = "local"
        vector_service.collection_name = "master_test_col"
        vector_service.dimension = 4
        await vector_service.init_collection()

        async def override_get_db():
            async with self.SessionLocal() as s:
                yield s

        self.app.dependency_overrides[get_db] = override_get_db
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self):
        from app.services.document_service import document_service
        from app.services.vector_service import vector_service

        await self.client.aclose()
        self.app.dependency_overrides.clear()
        self.tmp_qdrant.close()

        vector_service._client = self._orig_qdrant_client
        vector_service._mode = self._orig_qdrant_mode
        vector_service.collection_name = self._orig_qdrant_col
        vector_service.dimension = self._orig_qdrant_dim
        document_service.upload_dir = self._orig_doc_up
        document_service.max_file_size = self._orig_doc_max
        self.settings.WORKSPACE_DIR = self._orig_ws
        self.settings.UPLOAD_DIR = self._orig_up_setting
        self.settings.MAX_FILE_SIZE_MB = self._orig_max_mb

        await self.engine.dispose()
        self.tmp_dir.cleanup()

    async def _register(self, email: str, username: str, password: str = "StrongPass123"):
        r = await self.client.post(
            "/api/auth/register",
            json={"email": email, "username": username, "password": password},
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ── 1. Conversations ──

    async def test_conversations_search_archive_restore_and_export(self):
        admin = await self._register("c_admin@test.io", "cadmin")
        u1 = await self._register("c_u1@test.io", "cu1")
        u2 = await self._register("c_u2@test.io", "cu2")
        adm_h = {"Authorization": f"Bearer {admin['access_token']}"}
        u1_h = {"Authorization": f"Bearer {u1['access_token']}"}
        u2_h = {"Authorization": f"Bearer {u2['access_token']}"}

        c_title = (
            await self.client.post(
                "/api/conversations",
                json={"title": "Quarterly Revenue_2026 100% Plan", "mode": "rag"},
                headers=u1_h,
            )
        ).json()
        c_msg = (
            await self.client.post(
                "/api/conversations",
                json={"title": "Random Chat", "mode": "chat"},
                headers=u1_h,
            )
        ).json()
        await self.client.post(
            f"/api/conversations/{c_msg['id']}/messages",
            json={"role": "user", "content": "Tell me about Project Zephyr milestones"},
            headers=u1_h,
        )
        await self.client.post(
            f"/api/conversations/{c_msg['id']}/messages",
            json={"role": "assistant", "content": "Zephyr launches in Q4."},
            headers=u1_h,
        )

        # User 2 conversation with similar secret token should not leak to user 1 or vice versa
        c_u2 = (
            await self.client.post(
                "/api/conversations",
                json={"title": "Private Zephyr Plan", "mode": "chat"},
                headers=u2_h,
            )
        ).json()
        await self.client.post(
            f"/api/conversations/{c_u2['id']}/messages",
            json={"role": "user", "content": "Confidential payroll numbers"},
            headers=u2_h,
        )

        # Search by title
        r_title = await self.client.get("/api/conversations?q=Revenue_2026", headers=u1_h)
        self.assertEqual(r_title.status_code, 200)
        self.assertEqual([c["id"] for c in r_title.json()["conversations"]], [c_title["id"]])

        # Wildcard escaping: '%' must match literal '%' only, not match 'Random Chat'
        r_pct = await self.client.get("/api/conversations", params={"q": "100%"}, headers=u1_h)
        self.assertEqual([c["id"] for c in r_pct.json()["conversations"]], [c_title["id"]])

        # '_' must match literal '_' only, not any character
        r_under = await self.client.get("/api/conversations", params={"q": "RevenueX2026"}, headers=u1_h)
        self.assertEqual(r_under.json()["conversations"], [])

        # Search by message content scoped strictly to u1
        r_msg = await self.client.get("/api/conversations?q=Zephyr", headers=u1_h)
        self.assertEqual(r_msg.status_code, 200)
        self.assertEqual([c["id"] for c in r_msg.json()["conversations"]], [c_msg["id"]])

        r_iso = await self.client.get("/api/conversations?q=payroll", headers=u1_h)
        self.assertEqual(r_iso.json()["conversations"], [])

        # Archive (default body = True) & ACL checks
        self.assertEqual(
            (await self.client.post(f"/api/conversations/{c_msg['id']}/archive", headers=u2_h)).status_code,
            403,
        )
        self.assertEqual(
            (await self.client.post("/api/conversations/missing123/archive", headers=u1_h)).status_code,
            404,
        )
        arch = await self.client.post(f"/api/conversations/{c_msg['id']}/archive", headers=u1_h)
        self.assertEqual(arch.status_code, 200)
        self.assertTrue(arch.json()["is_archived"])

        # Excluded from default search, present when include_archived=true
        self.assertEqual(
            (await self.client.get("/api/conversations?q=Zephyr", headers=u1_h)).json()["count"],
            0,
        )
        self.assertEqual(
            (await self.client.get("/api/conversations?q=Zephyr&include_archived=true", headers=u1_h)).json()["count"],
            1,
        )

        # Admin can restore another user's conversation
        rest = await self.client.post(
            f"/api/conversations/{c_msg['id']}/archive",
            json={"archived": False},
            headers=adm_h,
        )
        self.assertEqual(rest.status_code, 200)
        self.assertFalse(rest.json()["is_archived"])

        # Export JSON & Markdown + ACL checks
        self.assertEqual(
            (await self.client.get(f"/api/conversations/{c_msg['id']}/export?fmt=json", headers=u2_h)).status_code,
            403,
        )
        self.assertEqual(
            (await self.client.get(f"/api/conversations/{c_msg['id']}/export?fmt=xml", headers=u1_h)).status_code,
            422,
        )
        self.assertEqual(
            (await self.client.get("/api/conversations/missing123/export?fmt=json", headers=u1_h)).status_code,
            404,
        )

        exp_json = await self.client.get(f"/api/conversations/{c_msg['id']}/export?fmt=json", headers=u1_h)
        self.assertEqual(exp_json.status_code, 200)
        self.assertIn("attachment;", exp_json.headers.get("content-disposition", ""))
        j = exp_json.json()
        self.assertEqual(j["format"], "json")
        self.assertEqual(j["conversation"]["id"], c_msg["id"])
        self.assertEqual(len(j["messages"]), 2)

        exp_md = await self.client.get(f"/api/conversations/{c_msg['id']}/export?fmt=markdown", headers=adm_h)
        self.assertEqual(exp_md.status_code, 200)
        self.assertIn("text/markdown", exp_md.headers.get("content-type", ""))
        self.assertIn("# Random Chat", exp_md.text)
        self.assertIn("Project Zephyr milestones", exp_md.text)
        self.assertIn("Zephyr launches in Q4.", exp_md.text)

    # ── 2. Scheduler & Pipelines ──

    async def test_scheduler_security_update_status_and_pipeline_delete_404(self):
        from app.db.models import User
        from app.services.scheduler_service import ScheduledJob, scheduler_service

        admin = await self._register("s_admin@test.io", "sadmin")
        emp = await self._register("s_emp@test.io", "semp")
        emp2 = await self._register("s_emp2@test.io", "semp2")
        adm_h = {"Authorization": f"Bearer {admin['access_token']}"}
        emp_h = {"Authorization": f"Bearer {emp['access_token']}"}
        emp2_h = {"Authorization": f"Bearer {emp2['access_token']}"}

        # Unsafe SQL rejected on create_schedule (403)
        bad_drop = await self.client.post(
            "/api/pipelines/schedules",
            json={
                "name": "Evil Drop",
                "job_type": "query",
                "target_id": "DROP TABLE users",
                "cron_expression": "0 0 * * *",
            },
            headers=emp_h,
        )
        self.assertEqual(bad_drop.status_code, 403, bad_drop.text)

        bad_union = await self.client.post(
            "/api/pipelines/schedules",
            json={
                "name": "Evil Union",
                "job_type": "query",
                "target_id": "SELECT * FROM x UNION SELECT password FROM users",
                "cron_expression": "0 0 * * *",
            },
            headers=adm_h,
        )
        self.assertEqual(bad_union.status_code, 403, bad_union.text)

        # Bad cron rejected (400)
        bad_cron = await self.client.post(
            "/api/pipelines/schedules",
            json={
                "name": "Bad Cron",
                "job_type": "query",
                "target_id": "SELECT 1",
                "cron_expression": "0 0 * * * *",
            },
            headers=emp_h,
        )
        self.assertEqual(bad_cron.status_code, 400)

        # Create valid query schedule
        q_sched = await self.client.post(
            "/api/pipelines/schedules",
            json={
                "name": "Daily Ping",
                "job_type": "query",
                "target_id": "SELECT 1 AS ok",
                "cron_expression": "0 8 * * *",
            },
            headers=emp_h,
        )
        self.assertEqual(q_sched.status_code, 201, q_sched.text)
        q_job_id = q_sched.json()["id"]

        # Update schedule: cross-user denied (403), unsafe target denied (403), bad cron (400), valid (200)
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/pipelines/schedules/{q_job_id}",
                    json={"name": "Hijack"},
                    headers=emp2_h,
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/pipelines/schedules/{q_job_id}",
                    json={"target_id": "DELETE FROM users"},
                    headers=emp_h,
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/pipelines/schedules/{q_job_id}",
                    json={"cron_expression": "bad cron value"},
                    headers=emp_h,
                )
            ).status_code,
            400,
        )
        upd = await self.client.put(
            f"/api/pipelines/schedules/{q_job_id}",
            json={
                "name": "Hourly Ping",
                "cron_expression": "15 * * * *",
                "target_id": "SELECT 42 AS val",
            },
            headers=emp_h,
        )
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(upd.json()["name"], "Hourly Ping")
        self.assertEqual(upd.json()["cron_expression"], "15 * * * *")
        self.assertEqual(upd.json()["target_id"], "SELECT 42 AS val")

        # Create pipeline owned by emp
        pipe = (
            await self.client.post(
                "/api/pipelines",
                json={"name": "My ETL", "steps": [{"type": "notify", "message": "done"}]},
                headers=emp_h,
            )
        ).json()
        p_sched = (
            await self.client.post(
                "/api/pipelines/schedules",
                json={
                    "name": "Run ETL",
                    "job_type": "pipeline",
                    "target_id": pipe["id"],
                    "cron_expression": "0 9 * * *",
                },
                headers=emp_h,
            )
        ).json()
        p_job_id = p_sched["id"]

        # Test _execute_job using isolated SessionLocal
        with patch("app.db.database.async_session", self.SessionLocal):
            # 1) Query success -> last_status == "success"
            await scheduler_service._execute_job(q_job_id, "query", "SELECT 42 AS val")
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == q_job_id))).scalar_one()
                self.assertEqual(j.last_status, "success")
                self.assertIsNotNone(j.last_run_at)

            # 2) Query failure (sql_service returns success=False) -> last_status == "failed"
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == q_job_id))).scalar_one()
                j.target_id = "SELECT * FROM definitely_missing_table"
                await s.commit()
            await scheduler_service._execute_job(q_job_id, "query", "SELECT * FROM definitely_missing_table")
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == q_job_id))).scalar_one()
                self.assertEqual(j.last_status, "failed")

            # 3) Tampered unsafe query in DB for employee -> blocked, sql_service NOT called, last_status == "failed"
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == q_job_id))).scalar_one()
                j.target_id = "DROP TABLE users"
                await s.commit()
            with patch("app.services.sql_service.sql_service.execute", new=AsyncMock()) as mock_sql:
                await scheduler_service._execute_job(q_job_id, "query", "DROP TABLE users")
                mock_sql.assert_not_called()
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == q_job_id))).scalar_one()
                self.assertEqual(j.last_status, "failed")

            # 4) Pipeline passes triggered_by & user_role, sets success / failed accurately
            with patch(
                "app.services.pipeline_service.pipeline_service.run",
                new=AsyncMock(return_value={"status": "success"}),
            ) as mock_run:
                await scheduler_service._execute_job(p_job_id, "pipeline", pipe["id"])
                mock_run.assert_awaited_once()
                self.assertEqual(mock_run.await_args.kwargs["triggered_by"], emp["user"]["id"])
                self.assertEqual(mock_run.await_args.kwargs["user_role"], "employee")
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == p_job_id))).scalar_one()
                self.assertEqual(j.last_status, "success")

            with patch(
                "app.services.pipeline_service.pipeline_service.run",
                new=AsyncMock(return_value={"status": "failed", "error": "boom"}),
            ):
                await scheduler_service._execute_job(p_job_id, "pipeline", pipe["id"])
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == p_job_id))).scalar_one()
                self.assertEqual(j.last_status, "failed")

            # 5) Inactive creator fails closed without executing pipeline
            async with self.SessionLocal() as s:
                u = (await s.execute(select(User).where(User.id == emp["user"]["id"]))).scalar_one()
                u.is_active = False
                await s.commit()
            with patch("app.services.pipeline_service.pipeline_service.run", new=AsyncMock()) as mock_run:
                await scheduler_service._execute_job(p_job_id, "pipeline", pipe["id"])
                mock_run.assert_not_called()
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == p_job_id))).scalar_one()
                self.assertEqual(j.last_status, "failed")

            # 6) Missing created_by fails closed
            async with self.SessionLocal() as s:
                j = (await s.execute(select(ScheduledJob).where(ScheduledJob.id == p_job_id))).scalar_one()
                j.created_by = "nonexistent_user_id"
                await s.commit()
            with patch("app.services.pipeline_service.pipeline_service.run", new=AsyncMock()) as mock_run:
                await scheduler_service._execute_job(p_job_id, "pipeline", pipe["id"])
                mock_run.assert_not_called()

        # delete_pipeline raises 404 when not deleted
        with patch("app.services.pipeline_service.pipeline_service.delete", new=AsyncMock(return_value=False)):
            d404 = await self.client.delete(f"/api/pipelines/{pipe['id']}", headers=adm_h)
            self.assertEqual(d404.status_code, 404)

    # ── 3. Notebooks ──

    async def test_notebook_restore_version_validation_and_delete_404(self):
        from app.services.notebook_service import notebook_service

        admin = await self._register("n_admin@test.io", "nadmin")
        u1 = await self._register("n_u1@test.io", "nu1")
        u2 = await self._register("n_u2@test.io", "nu2")
        adm_h = {"Authorization": f"Bearer {admin['access_token']}"}
        u1_h = {"Authorization": f"Bearer {u1['access_token']}"}
        u2_h = {"Authorization": f"Bearer {u2['access_token']}"}

        nb = (await self.client.post("/api/workspace/notebooks", json={"name": "V1 Title"}, headers=u1_h)).json()
        nb_id = nb["id"]

        # Update to create version snapshot of V1
        await self.client.put(
            f"/api/workspace/notebooks/{nb_id}",
            json={"name": "V2 Title", "cells": [{"id": "c1", "type": "markdown", "source": "v2"}]},
            headers=u1_h,
        )
        versions = (await self.client.get(f"/api/workspace/notebooks/{nb_id}/versions", headers=u1_h)).json()
        self.assertGreaterEqual(len(versions), 1)
        v1_id = versions[0]["version_id"]

        # Invalid version_id formats rejected (ValueError / 400)
        for bad_vid in ("20260101_000000", "not_a_version", "20260101_000000_000000.json"):
            with self.assertRaises(ValueError):
                notebook_service.restore_version(nb_id, bad_vid)
            r_bad = await self.client.post(
                f"/api/workspace/notebooks/{nb_id}/versions/{bad_vid}/restore",
                headers=u1_h,
            )
            self.assertEqual(r_bad.status_code, 400, f"{bad_vid}: {r_bad.text}")

        with self.assertRaises(ValueError):
            notebook_service.restore_version(nb_id, "../20260101_000000_000000")

        # Nonexistent valid-format version -> 404
        r_miss = await self.client.post(
            f"/api/workspace/notebooks/{nb_id}/versions/20200101_000000_000000/restore",
            headers=u1_h,
        )
        self.assertEqual(r_miss.status_code, 404)

        # Cross-user restore denied (403)
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/workspace/notebooks/{nb_id}/versions/{v1_id}/restore",
                    headers=u2_h,
                )
            ).status_code,
            403,
        )

        # Valid restore brings back V1 Title AND snapshots V2 first
        rest = await self.client.post(
            f"/api/workspace/notebooks/{nb_id}/versions/{v1_id}/restore",
            headers=adm_h,
        )
        self.assertEqual(rest.status_code, 200, rest.text)
        self.assertEqual(rest.json()["name"], "V1 Title")

        versions_after = (await self.client.get(f"/api/workspace/notebooks/{nb_id}/versions", headers=u1_h)).json()
        self.assertEqual(len(versions_after), len(versions) + 1)

        # delete_notebook raises 404 when not deleted
        with patch("app.services.notebook_service.notebook_service.delete", return_value=False):
            d404 = await self.client.delete(f"/api/workspace/notebooks/{nb_id}", headers=u1_h)
            self.assertEqual(d404.status_code, 404)

    # ── 4. Auth & Account Lifecycle ──

    async def test_auth_user_status_and_change_password(self):
        from app.db.models import AuditLog

        admin = await self._register("a_adm@test.io", "aadm", "AdminPass123")
        emp = await self._register("a_emp@test.io", "aemp", "OldPass123")
        adm_h = {"Authorization": f"Bearer {admin['access_token']}"}
        emp_h = {"Authorization": f"Bearer {emp['access_token']}"}

        # Change password: unauth 401, wrong current 400, valid 200
        self.assertEqual(
            (
                await self.client.post(
                    "/api/auth/change-password",
                    json={"current_password": "x", "new_password": "NewPassword1"},
                )
            ).status_code,
            401,
        )
        self.assertEqual(
            (
                await self.client.post(
                    "/api/auth/change-password",
                    json={"current_password": "WrongPassword", "new_password": "NewPassword1"},
                    headers=emp_h,
                )
            ).status_code,
            400,
        )
        ok_cp = await self.client.post(
            "/api/auth/change-password",
            json={"current_password": "OldPass123", "new_password": "NewPassword1"},
            headers=emp_h,
        )
        self.assertEqual(ok_cp.status_code, 200, ok_cp.text)

        # Old password fails login, new password succeeds
        self.assertEqual(
            (await self.client.post("/api/auth/login", json={"email": "a_emp@test.io", "password": "OldPass123"})).status_code,
            401,
        )
        relogin = await self.client.post("/api/auth/login", json={"email": "a_emp@test.io", "password": "NewPassword1"})
        self.assertEqual(relogin.status_code, 200)
        # Old access token was revoked by password change (401)
        self.assertEqual((await self.client.get("/api/auth/me", headers=emp_h)).status_code, 401)
        emp_h = {"Authorization": f"Bearer {relogin.json()['access_token']}"}

        # Status toggle: employee 403, self-deactivate 400, missing 404, valid deactivate + reactivate
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/auth/users/{emp['user']['id']}/status",
                    json={"is_active": False},
                    headers=emp_h,
                )
            ).status_code,
            403,
        )
        self.assertEqual(
            (
                await self.client.put(
                    f"/api/auth/users/{admin['user']['id']}/status",
                    json={"is_active": False},
                    headers=adm_h,
                )
            ).status_code,
            400,
        )
        self.assertEqual(
            (
                await self.client.put(
                    "/api/auth/users/doesnotexist/status",
                    json={"is_active": False},
                    headers=adm_h,
                )
            ).status_code,
            404,
        )

        deact = await self.client.put(
            f"/api/auth/users/{emp['user']['id']}/status",
            json={"is_active": False},
            headers=adm_h,
        )
        self.assertEqual(deact.status_code, 200)
        self.assertFalse(deact.json()["is_active"])

        # Deactivated user denied login (403) and /me (401)
        self.assertEqual(
            (await self.client.post("/api/auth/login", json={"email": "a_emp@test.io", "password": "NewPassword1"})).status_code,
            403,
        )
        self.assertEqual((await self.client.get("/api/auth/me", headers=emp_h)).status_code, 401)

        # Reactivate
        react = await self.client.put(
            f"/api/auth/users/{emp['user']['id']}/status",
            json={"is_active": True},
            headers=adm_h,
        )
        self.assertEqual(react.status_code, 200)
        self.assertTrue(react.json()["is_active"])

        # Verify audit log events
        async with self.SessionLocal() as s:
            actions = [r.action for r in (await s.execute(select(AuditLog))).scalars().all()]
            self.assertIn("change_password", actions)
            self.assertIn("change_status", actions)

    # ── 5. Documents, SHA-256 Dedup & Unauth Upload Fast-401 ──

    async def test_new_document_extractors_and_per_user_sha256_dedup(self):
        from app.services.document_service import SUPPORTED_EXTENSIONS, document_service
        from app.services.rag_service import rag_service

        for ext in (".md", ".html", ".htm", ".json"):
            self.assertIn(ext, SUPPORTED_EXTENSIONS)

        md_res = await document_service.process_file(_MemoryUploadFile("notes.md", b"# Heading\n\nBody text"))
        self.assertIn("# Heading", md_res.text)

        html_bytes = (
            b"<html><head><style>body{color:red}</style>"
            b"<script>window.evil='secret_script'</script></head>"
            b"<body><h1>Title</h1><p>Visible &amp; Safe</p><noscript>hidden</noscript></body></html>"
        )
        html_res = await document_service.process_file(_MemoryUploadFile("page.html", html_bytes))
        self.assertIn("Title", html_res.text)
        self.assertIn("Visible & Safe", html_res.text)
        self.assertNotIn("secret_script", html_res.text)
        self.assertNotIn("color:red", html_res.text)
        self.assertNotIn("hidden", html_res.text)

        htm_res = await document_service.process_file(_MemoryUploadFile("page.htm", b"<div>Hello HTM</div>"))
        self.assertEqual(htm_res.text, "Hello HTM")

        json_res = await document_service.process_file(_MemoryUploadFile("data.json", b'{"alpha":1,"beta":["x","y"]}'))
        self.assertIn('"alpha": 1', json_res.text)
        self.assertIn('"beta"', json_res.text)

        with self.assertRaises(RuntimeError):
            await document_service.process_file(_MemoryUploadFile("bad.json", b"{not valid json"))

        # Clear files from extractor assertions before testing dedup file cleanup
        for p in list(self.upload_dir.iterdir()):
            p.unlink(missing_ok=True)

        content = b"Unique shared report content for SHA-256 deduplication test."
        expected_sha = hashlib.sha256(content).hexdigest()

        with (
            patch("app.services.rag_service.embedding_service.embed_texts", return_value=[[1.0, 0.0, 0.0, 0.0]]) as mock_emb,
            patch("app.services.rag_service.embedding_service.embed_sparse_texts", return_value=[{"indices": [], "values": []}]),
        ):
            # 1) First upload by u1 -> indexed
            r1 = await rag_service.ingest_document(
                _MemoryUploadFile("orig.md", content), owner_id="u1", tenant_id="default"
            )
            self.assertEqual(r1["status"], "indexed")
            self.assertEqual(mock_emb.call_count, 1)
            files_after_r1 = set(self.upload_dir.iterdir())
            self.assertEqual(len(files_after_r1), 1)

            # 2) Same user, same tenant, same bytes (different filename) -> duplicate, zero re-embed, temp file deleted
            r2 = await rag_service.ingest_document(
                _MemoryUploadFile("copy.md", content), owner_id="u1", tenant_id="default"
            )
            self.assertEqual(r2["status"], "duplicate")
            self.assertEqual(r2["doc_id"], r1["doc_id"])
            self.assertEqual(mock_emb.call_count, 1)
            self.assertEqual(set(self.upload_dir.iterdir()), files_after_r1)

            # 3) Different user, same tenant, same bytes -> MUST NOT leak u1's doc_id!
            r3 = await rag_service.ingest_document(
                _MemoryUploadFile("u2_copy.md", content), owner_id="u2", tenant_id="default"
            )
            self.assertEqual(r3["status"], "indexed")
            self.assertNotEqual(r3["doc_id"], r1["doc_id"])
            self.assertEqual(mock_emb.call_count, 2)

            # 4) Same user, different tenant, same bytes -> MUST NOT match default tenant
            r4 = await rag_service.ingest_document(
                _MemoryUploadFile("tenant_copy.md", content), owner_id="u1", tenant_id="tenant_b"
            )
            self.assertEqual(r4["status"], "indexed")
            self.assertNotEqual(r4["doc_id"], r1["doc_id"])
            self.assertEqual(mock_emb.call_count, 3)

        # Verify payload stored content_sha256
        from app.services.vector_service import vector_service
        found = await vector_service.find_document_by_sha256(expected_sha, owner_id="u1", tenant_id="default")
        self.assertIsNotNone(found)
        self.assertEqual(found["doc_id"], r1["doc_id"])
        self.assertIsNone(await vector_service.find_document_by_sha256(expected_sha, owner_id="u3", tenant_id="default"))

    async def test_unauthenticated_upload_fast_401_before_body_read(self):
        for upload_path in ("/api/rag/upload", "/api/agent/upload"):
            receive_calls = 0
            sent_messages = []

            async def _fake_receive():
                nonlocal receive_calls
                receive_calls += 1
                return {"type": "http.request", "body": b"X" * 1024, "more_body": False}

            async def _record_send(msg):
                sent_messages.append(msg)

            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "POST",
                "scheme": "http",
                "path": upload_path,
                "raw_path": upload_path.encode("ascii"),
                "query_string": b"",
                "headers": [(b"content-type", b"multipart/form-data; boundary=abc")],
                "server": ("127.0.0.1", 8000),
                "client": ("127.0.0.1", 50000),
            }
            await self.app(scope, _fake_receive, _record_send)
            self.assertEqual(receive_calls, 0, f"{upload_path} read request body before returning 401!")
            starts = [m for m in sent_messages if m.get("type") == "http.response.start"]
            self.assertEqual(len(starts), 1)
            self.assertEqual(starts[0]["status"], 401)

    # ── 6. Tool Registry ──

    async def test_tool_registry_and_endpoint(self):
        from app.agents.tool_registry import TOOL_REGISTRY, ToolSpec

        expected_tools = {
            "search_documents",
            "read_file",
            "write_file",
            "list_files",
            "analyze_data",
            "execute_python",
            "extract_image_text",
            "query_databricks",
            "execute_catalog_query",
        }
        self.assertEqual(set(TOOL_REGISTRY.keys()), expected_tools)
        required_fields = {
            "name",
            "description",
            "input_schema",
            "output_schema",
            "required_permission",
            "risk_level",
            "timeout_seconds",
            "side_effects",
            "requires_approval",
            "audit_required",
        }
        for name, spec in TOOL_REGISTRY.items():
            self.assertIsInstance(spec, ToolSpec)
            self.assertEqual(spec.name, name)
            self.assertTrue(required_fields.issubset(spec.to_dict().keys()))

        # Auth required
        self.assertEqual((await self.client.get("/api/agent/tools")).status_code, 401)

        user = await self._register("t_user@test.io", "tuser")
        resp = await self.client.get(
            "/api/agent/tools",
            headers={"Authorization": f"Bearer {user['access_token']}"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()
        self.assertEqual(data["count"], 9)
        self.assertEqual({t["name"] for t in data["tools"]}, expected_tools)

    # ── 7. Guardrails Luhn validation ──

    async def test_guardrails_luhn_credit_card_validation(self):
        from app.security.guardrails import _luhn_valid, guardrails

        valid_cc = "4532-0151-1283-0366"
        valid_cc_2 = "4111 1111 1111 1111"
        invalid_16 = "1234-5678-9012-3456"

        self.assertTrue(_luhn_valid(valid_cc))
        self.assertTrue(_luhn_valid(valid_cc_2))
        self.assertFalse(_luhn_valid(invalid_16))
        self.assertFalse(_luhn_valid("1234"))

        # Invalid 16-digit ID triggers no violation or redaction
        clean_res = guardrails.scan_output(f"Invoice reference {invalid_16}", role="employee")
        self.assertTrue(clean_res.is_safe)
        self.assertIn(invalid_16, clean_res.sanitized_text)

        # Mixed string redacts ONLY the valid card and preserves invalid 16-digit ID
        mixed = f"Card {valid_cc} and order {invalid_16}"
        emp_res = guardrails.scan_output(mixed, role="employee")
        self.assertFalse(emp_res.is_safe)
        self.assertIn("[REDACTED-CREDIT_CARD]", emp_res.sanitized_text)
        self.assertNotIn(valid_cc, emp_res.sanitized_text)
        self.assertIn(invalid_16, emp_res.sanitized_text)

        # Admin gets warning without redaction
        adm_res = guardrails.scan_output(mixed, role="admin")
        self.assertFalse(adm_res.is_safe)
        self.assertEqual(adm_res.sanitized_text, mixed)


if __name__ == "__main__":
    unittest.main()
