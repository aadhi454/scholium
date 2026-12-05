"""Background job status and Server-Sent Events (SSE) progress streaming."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from scholium_api.adapters.events import get_event_bus
from scholium_api.auth.deps import CurrentUser, DbSession, get_course_membership
from scholium_api.db.models import GenerationJob
from scholium_api.db.session import get_session_factory

router = APIRouter(prefix="/v1/jobs", tags=["jobs"])


class JobResponse(BaseModel):
    id: str
    course_id: str
    pack_id: str | None
    document_id: str | None
    job_type: str
    status: str
    progress_pct: int
    current_stage: str
    error_message: str | None = None
    created_at: datetime


def _job_event_dict(job: GenerationJob) -> dict[str, object]:
    return {
        "job_id": job.id,
        "status": job.status,
        "progress_pct": job.progress_pct,
        "current_stage": job.current_stage,
        "error_message": job.error_message,
    }


@router.get("/{job_id}", response_model=JobResponse)
async def get_job_status(job_id: str, user: CurrentUser, db: DbSession) -> JobResponse:
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    await get_course_membership(job.course_id, user, db)
    return JobResponse(
        id=job.id,
        course_id=job.course_id,
        pack_id=job.pack_id,
        document_id=job.document_id,
        job_type=job.job_type,
        status=job.status,
        progress_pct=job.progress_pct,
        current_stage=job.current_stage,
        error_message=job.error_message,
        created_at=job.created_at,
    )


@router.get("/{job_id}/events")
async def stream_job_events(job_id: str, user: CurrentUser, db: DbSession) -> StreamingResponse:
    job = await db.get(GenerationJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    await get_course_membership(job.course_id, user, db)

    initial_payload = _job_event_dict(job)

    async def event_stream() -> AsyncIterator[str]:
        yield f"data: {json.dumps(initial_payload)}\n\n"
        if initial_payload["status"] in {"completed", "failed"}:
            return

        sub_iter = get_event_bus().subscribe(job_id).__aiter__()
        factory = get_session_factory()

        while True:
            try:
                evt = await asyncio.wait_for(sub_iter.__anext__(), timeout=1.5)
                yield f"data: {json.dumps(evt)}\n\n"
                if evt.get("status") in {"completed", "failed"}:
                    break
            except TimeoutError:
                async with factory() as check_db:
                    fresh = await check_db.get(GenerationJob, job_id)
                    if fresh is None:
                        break
                    snap = _job_event_dict(fresh)
                    yield f"data: {json.dumps(snap)}\n\n"
                    if fresh.status in {"completed", "failed"}:
                        break
            except StopAsyncIteration:
                break

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
