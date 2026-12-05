"""Job queue dispatcher: ARQ Redis in production, asyncio background tasks for zero-infra dev."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from arq import create_pool
from arq.connections import RedisSettings

from scholium_api.config import get_settings

logger = logging.getLogger(__name__)
_background_tasks: set[asyncio.Task[Any]] = set()


def _track_task(task: asyncio.Task[Any]) -> None:
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


async def enqueue_ingest_pdf(document_id: str, job_id: str) -> None:
    settings = get_settings()
    if settings.queue_backend == "redis" and settings.redis_url:
        pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
        try:
            await pool.enqueue_job("run_ingest_pdf_task", document_id, job_id)
        finally:
            await pool.close()
        return

    from scholium_worker.tasks.ingest_pdf import run_ingest_pdf_task

    task = asyncio.create_task(run_ingest_pdf_task({}, document_id, job_id))
    _track_task(task)


async def enqueue_generate_pack(
    *, pack_id: str, job_id: str, mcq_count: int, short_answer_count: int
) -> None:
    settings = get_settings()
    if settings.queue_backend == "redis" and settings.redis_url:
        pool = await create_pool(RedisSettings.from_dsn(settings.redis_url))
        try:
            await pool.enqueue_job(
                "run_generate_pack_task",
                pack_id=pack_id,
                job_id=job_id,
                mcq_count=mcq_count,
                short_answer_count=short_answer_count,
            )
        finally:
            await pool.close()
        return

    from scholium_worker.tasks.generate_pack import run_generate_pack_task

    task = asyncio.create_task(
        run_generate_pack_task(
            {},
            pack_id=pack_id,
            job_id=job_id,
            mcq_count=mcq_count,
            short_answer_count=short_answer_count,
        )
    )
    _track_task(task)
