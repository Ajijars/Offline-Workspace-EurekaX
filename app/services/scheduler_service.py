"""
Scheduler Service — cron-based job scheduling for pipelines and queries.

Uses APScheduler for recurring job execution.
When APScheduler is NOT installed, scheduling is disabled loudly (no hidden
in-memory fallback timer exists).
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, DateTime, String, Boolean, select, desc
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import Base

logger = logging.getLogger(__name__)

_APSCHEDULER_AVAILABLE = False
try:
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger
    _APSCHEDULER_AVAILABLE = True
except ImportError:
    pass


class ScheduledJob(Base):
    __tablename__ = "scheduled_jobs"

    id = Column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    name = Column(String(255), nullable=False)
    job_type = Column(String(50), nullable=False)  # pipeline, query, notebook
    target_id = Column(String(255), nullable=False)
    cron_expression = Column(String(100), nullable=False)
    is_active = Column(Boolean, default=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    last_status = Column(String(20), nullable=True)
    created_by = Column(String(32), nullable=True)
    created_at = Column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class SchedulerService:
    """Manage scheduled jobs."""

    def __init__(self):
        self._scheduler = None
        if _APSCHEDULER_AVAILABLE:
            self._scheduler = AsyncIOScheduler()

    def start(self):
        if not self._scheduler:
            logger.warning(
                "[Scheduler] APScheduler is NOT installed — recurring cron jobs are persisted "
                "but will NOT execute automatically until APScheduler==3.10.4 is installed."
            )
            return
        if not self._scheduler.running:
            self._scheduler.start()
            logger.info("[Scheduler] APScheduler started")

    def stop(self):
        if self._scheduler and self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def status(self) -> dict:
        """Report honest scheduler runtime state (never claim operational unless running)."""
        running = bool(self._scheduler and self._scheduler.running)
        job_count = len(self._scheduler.get_jobs()) if running else 0
        return {
            "apscheduler_installed": _APSCHEDULER_AVAILABLE,
            "running": running,
            "operational": _APSCHEDULER_AVAILABLE and running,
            "scheduled_jobs_count": job_count,
        }

    async def load_persisted_jobs(self) -> None:
        """Reload active scheduled jobs from SQLite on server startup."""
        if not self._scheduler:
            return
        from app.db.database import async_session
        async with async_session() as db:
            jobs = await self.list_jobs(db)
            loaded = 0
            for j in jobs:
                if not j.get("is_active"):
                    continue
                parts = (j.get("cron_expression") or "").split()
                if len(parts) != 5:
                    continue
                try:
                    trigger = CronTrigger(
                        minute=parts[0], hour=parts[1],
                        day=parts[2], month=parts[3], day_of_week=parts[4],
                    )
                    self._scheduler.add_job(
                        self._execute_job, trigger,
                        id=j["id"], args=[j["id"], j["job_type"], j["target_id"]],
                        replace_existing=True,
                    )
                    loaded += 1
                except Exception as e:
                    logger.error("[Scheduler] Failed to reload job %s: %s", j["id"], e)
            if loaded:
                logger.info("[Scheduler] Reloaded %d active job(s)", loaded)

    async def create_job(
        self, db: AsyncSession, *, name: str, job_type: str,
        target_id: str, cron_expression: str, created_by: Optional[str] = None,
    ) -> dict:
        job = ScheduledJob(
            name=name, job_type=job_type, target_id=target_id,
            cron_expression=cron_expression, created_by=created_by,
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)

        # Register with APScheduler if available
        if self._scheduler:
            try:
                parts = cron_expression.split()
                if len(parts) == 5:
                    trigger = CronTrigger(
                        minute=parts[0], hour=parts[1],
                        day=parts[2], month=parts[3], day_of_week=parts[4],
                    )
                    self._scheduler.add_job(
                        self._execute_job, trigger,
                        id=job.id, args=[job.id, job_type, target_id],
                        replace_existing=True,
                    )
            except Exception as e:
                logger.error("[Scheduler] Failed to register job: %s", e)

        return self._job_to_dict(job)

    async def list_jobs(self, db: AsyncSession) -> list[dict]:
        result = await db.execute(select(ScheduledJob).order_by(desc(ScheduledJob.created_at)))
        return [self._job_to_dict(j) for j in result.scalars().all()]

    async def get_job(self, db: AsyncSession, job_id: str) -> Optional[dict]:
        result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
        job = result.scalar_one_or_none()
        return self._job_to_dict(job) if job else None

    async def update_job(
        self,
        db: AsyncSession,
        job_id: str,
        *,
        name: Optional[str] = None,
        cron_expression: Optional[str] = None,
        target_id: Optional[str] = None,
    ) -> Optional[dict]:
        result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
        job = result.scalar_one_or_none()
        if not job:
            return None

        if name is not None:
            job.name = name
        if cron_expression is not None:
            job.cron_expression = cron_expression
        if target_id is not None:
            job.target_id = target_id

        await db.commit()
        await db.refresh(job)

        if self._scheduler:
            try:
                parts = (job.cron_expression or "").split()
                if len(parts) == 5:
                    trigger = CronTrigger(
                        minute=parts[0], hour=parts[1],
                        day=parts[2], month=parts[3], day_of_week=parts[4],
                    )
                    self._scheduler.add_job(
                        self._execute_job, trigger,
                        id=job.id, args=[job.id, job.job_type, job.target_id],
                        replace_existing=True,
                    )
                    if not job.is_active:
                        self._scheduler.pause_job(job.id)
            except Exception as e:
                logger.error("[Scheduler] Failed to reschedule job %s: %s", job.id, e)

        return self._job_to_dict(job)

    async def delete_job(self, db: AsyncSession, job_id: str) -> bool:
        result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
        job = result.scalar_one_or_none()
        if not job:
            return False

        if self._scheduler:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:
                pass

        await db.delete(job)
        await db.commit()
        return True

    async def toggle_job(self, db: AsyncSession, job_id: str) -> Optional[dict]:
        result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
        job = result.scalar_one_or_none()
        if not job:
            return None
        job.is_active = not job.is_active
        await db.commit()
        await db.refresh(job)

        if self._scheduler:
            if job.is_active:
                try:
                    self._scheduler.resume_job(job_id)
                except Exception:
                    pass
            else:
                try:
                    self._scheduler.pause_job(job_id)
                except Exception:
                    pass

        return self._job_to_dict(job)

    async def _execute_job(self, job_id: str, job_type: str, target_id: str):
        """Execute a scheduled job with fail-closed creator/RBAC validation."""
        logger.info("[Scheduler] Executing job %s (type=%s, target=%s)", job_id, job_type, target_id)
        from app.db.database import async_session
        from app.db.models import User

        status = "failed"
        try:
            async with async_session() as db:
                result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
                job = result.scalar_one_or_none()
                if not job:
                    logger.warning("[Scheduler] Job %s not found; aborting execution", job_id)
                    return

                effective_type = job.job_type or job_type
                effective_target = job.target_id or target_id

                # Fail closed if creator is missing or inactive
                if not job.created_by:
                    logger.warning("[Scheduler] Job %s has no created_by owner; failing closed", job_id)
                else:
                    user_res = await db.execute(select(User).where(User.id == job.created_by))
                    creator = user_res.scalar_one_or_none()
                    if creator is None or not creator.is_active:
                        logger.warning(
                            "[Scheduler] Creator %s for job %s missing or inactive; failing closed",
                            job.created_by,
                            job_id,
                        )
                    elif effective_type == "pipeline":
                        from app.services.pipeline_service import pipeline_service
                        pipe_res = await pipeline_service.run(
                            db,
                            effective_target,
                            triggered_by=creator.id,
                            user_role=creator.role,
                        )
                        if pipe_res.get("status") == "success" and pipe_res.get("success", True) is not False:
                            status = "success"
                    elif effective_type == "query":
                        from app.security.query_sanitizer import query_sanitizer
                        from app.services.sql_service import sql_service

                        check = query_sanitizer.sanitize_sql(effective_target, role=creator.role)
                        int_check = query_sanitizer.check_internal_tables(effective_target, role=creator.role)
                        if not check.is_safe:
                            logger.warning(
                                "[Scheduler] Blocked unsafe scheduled query %s for role=%s: %s",
                                job_id,
                                creator.role,
                                check.blocked_reason,
                            )
                        elif not int_check.is_safe:
                            logger.warning(
                                "[Scheduler] Blocked internal-table scheduled query %s: %s",
                                job_id,
                                int_check.blocked_reason,
                            )
                        else:
                            sql_res = await sql_service.execute(
                                db,
                                sql=effective_target,
                                user_id=creator.id,
                                user_role=creator.role,
                                enforce_read_only=(creator.role != "admin"),
                            )
                            if sql_res.get("success") is True:
                                status = "success"
                    else:
                        logger.warning("[Scheduler] Unsupported job_type=%s for job %s", effective_type, job_id)

                # Update last run status on the persisted record
                result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
                job = result.scalar_one_or_none()
                if job:
                    job.last_run_at = datetime.now(timezone.utc)
                    job.last_status = status
                    await db.commit()
        except Exception as e:
            logger.error("[Scheduler] Job %s failed: %s", job_id, e)
            try:
                async with async_session() as db:
                    result = await db.execute(select(ScheduledJob).where(ScheduledJob.id == job_id))
                    job = result.scalar_one_or_none()
                    if job:
                        job.last_run_at = datetime.now(timezone.utc)
                        job.last_status = "failed"
                        await db.commit()
            except Exception as upd_err:
                logger.error("[Scheduler] Failed to record failure status for job %s: %s", job_id, upd_err)

    @staticmethod
    def _job_to_dict(job: ScheduledJob) -> dict:
        return {
            "id": job.id, "name": job.name, "job_type": job.job_type,
            "target_id": job.target_id, "cron_expression": job.cron_expression,
            "is_active": job.is_active,
            "last_run_at": job.last_run_at.isoformat() if job.last_run_at else None,
            "last_status": job.last_status,
            "created_by": job.created_by,
            "created_at": job.created_at.isoformat() if job.created_at else "",
        }


scheduler_service = SchedulerService()
