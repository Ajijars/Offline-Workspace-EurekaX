"""
Pipeline API Router — ETL pipelines, execution, scheduling.
"""

import logging
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from typing import Optional
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.security import get_current_user
from app.db.database import get_db
from app.db.models import User
from app.services.pipeline_service import pipeline_service
from app.services.scheduler_service import scheduler_service

logger = logging.getLogger(__name__)
pipeline_router = APIRouter(prefix="/api/pipelines", tags=["Pipelines"])


class CreatePipelineRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    description: str = ""
    steps: list[dict] = Field(..., min_length=1)

class CreateScheduleRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    # Only implemented scheduled job types (notebook scheduling is not implemented yet).
    job_type: str = Field(..., pattern="^(pipeline|query)$")
    target_id: str = Field(..., min_length=1)
    cron_expression: str = Field(..., min_length=9)


class UpdateScheduleRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    target_id: Optional[str] = Field(default=None, min_length=1)
    cron_expression: Optional[str] = Field(default=None, min_length=9)


# ── Helpers ──

async def _require_pipe_access(p: dict, user: User):
    if not p:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    if user.role != "admin" and p.get("created_by") != user.id:
        raise HTTPException(status_code=403, detail="Not authorized to access this pipeline")


def _validate_cron_expression(cron_expression: str) -> None:
    parts = (cron_expression or "").split()
    if len(parts) != 5:
        raise HTTPException(status_code=400, detail="cron_expression must have exactly 5 whitespace-separated fields")
    try:
        from apscheduler.triggers.cron import CronTrigger
        CronTrigger(
            minute=parts[0], hour=parts[1],
            day=parts[2], month=parts[3], day_of_week=parts[4],
        )
    except ImportError:
        pass
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid cron_expression: {exc}")


async def _validate_schedule_target(db: AsyncSession, job_type: str, target_id: str, user: User) -> None:
    if job_type == "pipeline":
        p = await pipeline_service.get(db, target_id)
        await _require_pipe_access(p, user)
    elif job_type == "notebook":
        from app.services.notebook_service import notebook_service
        nb = notebook_service.get(target_id)
        if not nb:
            raise HTTPException(status_code=404, detail="Notebook not found")
        if user.role != "admin" and nb.get("created_by") != user.id:
            raise HTTPException(status_code=403, detail="Not authorized to schedule this notebook")
    elif job_type == "query":
        if not (target_id or "").strip():
            raise HTTPException(status_code=400, detail="Query target_id cannot be empty")
        from app.security.query_sanitizer import query_sanitizer
        check = query_sanitizer.sanitize_sql(target_id, role=user.role)
        if not check.is_safe:
            raise HTTPException(status_code=403, detail=check.blocked_reason)
        int_check = query_sanitizer.check_internal_tables(target_id, role=user.role)
        if not int_check.is_safe:
            raise HTTPException(status_code=403, detail=int_check.blocked_reason)


# ── Pipelines ──

@pipeline_router.get("")
async def list_pipelines(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    all_p = await pipeline_service.list_all(db)
    if user.role != "admin":
        return [p for p in all_p if p.get("created_by") == user.id]
    return all_p

@pipeline_router.post("", status_code=201)
async def create_pipeline(body: CreatePipelineRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await pipeline_service.create(db, name=body.name, steps=body.steps, description=body.description, created_by=user.id)

@pipeline_router.get("/{pipeline_id}")
async def get_pipeline(pipeline_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await pipeline_service.get(db, pipeline_id)
    await _require_pipe_access(p, user)
    return p

@pipeline_router.put("/{pipeline_id}")
async def update_pipeline(pipeline_id: str, body: CreatePipelineRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await pipeline_service.get(db, pipeline_id)
    await _require_pipe_access(p, user)
    updated = await pipeline_service.update(db, pipeline_id, name=body.name, steps=body.steps, description=body.description)
    if not updated:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return updated

@pipeline_router.delete("/{pipeline_id}")
async def delete_pipeline(pipeline_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await pipeline_service.get(db, pipeline_id)
    await _require_pipe_access(p, user)
    
    deleted = await pipeline_service.delete(db, pipeline_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return {"status": "deleted"}

@pipeline_router.post("/{pipeline_id}/run")
async def run_pipeline(pipeline_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await pipeline_service.get(db, pipeline_id)
    await _require_pipe_access(p, user)
    
    result = await pipeline_service.run(db, pipeline_id, triggered_by=user.id, user_role=user.role)
    if not result.get("success", True) and "not found" in result.get("error", "").lower():
        raise HTTPException(status_code=404, detail="Pipeline not found")
    return result

@pipeline_router.get("/{pipeline_id}/runs")
async def get_runs(pipeline_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    p = await pipeline_service.get(db, pipeline_id)
    await _require_pipe_access(p, user)
    
    return await pipeline_service.get_runs(db, pipeline_id)


# ── Schedules ──

@pipeline_router.get("/schedules/all")
async def list_schedules(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    all_s = await scheduler_service.list_jobs(db)
    if user.role != "admin":
        return [s for s in all_s if s.get("created_by") == user.id]
    return all_s

@pipeline_router.post("/schedules", status_code=201)
async def create_schedule(body: CreateScheduleRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    _validate_cron_expression(body.cron_expression)
    await _validate_schedule_target(db, body.job_type, body.target_id, user)

    return await scheduler_service.create_job(db, name=body.name, job_type=body.job_type, target_id=body.target_id, cron_expression=body.cron_expression, created_by=user.id)

@pipeline_router.put("/schedules/{job_id}")
async def update_schedule(job_id: str, body: UpdateScheduleRequest, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await scheduler_service.get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if user.role != "admin" and job.get("created_by") != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    if body.cron_expression is not None:
        _validate_cron_expression(body.cron_expression)
    if body.target_id is not None:
        await _validate_schedule_target(db, job["job_type"], body.target_id, user)

    updated = await scheduler_service.update_job(
        db,
        job_id,
        name=body.name,
        cron_expression=body.cron_expression,
        target_id=body.target_id,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Schedule not found")
    return updated

@pipeline_router.delete("/schedules/{job_id}")
async def delete_schedule(job_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await scheduler_service.get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if user.role != "admin" and job.get("created_by") != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    await scheduler_service.delete_job(db, job_id)
    return {"status": "deleted"}

@pipeline_router.put("/schedules/{job_id}/toggle")
async def toggle_schedule(job_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    job = await scheduler_service.get_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Schedule not found")
    if user.role != "admin" and job.get("created_by") != user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    return await scheduler_service.toggle_job(db, job_id)
