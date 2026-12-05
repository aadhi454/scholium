"""ARQ Worker entrypoint for Redis-backed production deployments."""

from __future__ import annotations

from arq.connections import RedisSettings

from scholium_api.config import get_settings
from scholium_worker.tasks.generate_pack import run_generate_pack_task
from scholium_worker.tasks.ingest_pdf import run_ingest_pdf_task


def _redis_settings() -> RedisSettings:
    settings = get_settings()
    if settings.redis_url:
        return RedisSettings.from_dsn(settings.redis_url)
    return RedisSettings()


class WorkerSettings:
    functions = [run_ingest_pdf_task, run_generate_pack_task]
    redis_settings = _redis_settings()
    max_jobs = 10
    job_timeout = 300
