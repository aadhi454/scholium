"""Scholium FastAPI application factory, middleware, and health checks."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from starlette.exceptions import HTTPException as StarletteHTTPException

from scholium_api.auth.router import router as auth_router
from scholium_api.config import get_settings
from scholium_api.db.session import get_engine, init_db
from scholium_api.modules.assessments.router import router as assessments_router
from scholium_api.modules.corpus.router import router as corpus_router
from scholium_api.modules.courses.router import router as courses_router
from scholium_api.modules.integrations.router import router as integrations_router
from scholium_api.modules.jobs.router import router as jobs_router
from scholium_api.modules.studio.router import router as studio_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("scholium_api")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:  # noqa: ARG001
    settings = get_settings()
    settings.ensure_local_dirs()
    await init_db()
    logger.info(
        "Scholium API initialized (env=%s, db=%s)",
        settings.app_env,
        "postgres" if settings.is_postgres else "sqlite",
    )
    yield
    logger.info("Scholium API shutting down")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Scholium API",
        version="0.1.0",
        description="Source-grounded curriculum authoring, evidence studio, and diagnostic assessments.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def request_tracing(request: Request, call_next):  # type: ignore[no-untyped-def]
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        started = time.perf_counter()
        response = await call_next(request)
        elapsed = (time.perf_counter() - started) * 1000
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Process-Time-Ms"] = f"{elapsed:.2f}"
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_exc_handler(request: Request, exc: StarletteHTTPException):  # type: ignore[no-untyped-def]
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": "http_error",
                "message": exc.detail,
                "request_id": getattr(request.state, "request_id", None),
            },
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def val_exc_handler(request: Request, exc: RequestValidationError):  # type: ignore[no-untyped-def]
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            content={
                "code": "validation_error",
                "message": "Request validation failed.",
                "details": jsonable_encoder(exc.errors()),
                "request_id": getattr(request.state, "request_id", None),
            },
        )

    @app.get("/v1/health", tags=["system"])
    async def health() -> dict[str, object]:
        cfg = get_settings()
        db_ok = False
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
        return {
            "status": "ok" if db_ok else "degraded",
            "app": cfg.app_name,
            "environment": cfg.app_env,
            "database": "postgres" if cfg.is_postgres else "sqlite",
            "queue_backend": cfg.queue_backend,
            "storage_backend": cfg.storage_backend,
            "llm_provider": cfg.llm_provider,
            "ai_configured": cfg.ai_configured,
        }

    app.include_router(auth_router)
    app.include_router(courses_router)
    app.include_router(corpus_router)
    app.include_router(jobs_router)
    app.include_router(studio_router)
    app.include_router(assessments_router)
    app.include_router(integrations_router)

    return app


app = create_app()
