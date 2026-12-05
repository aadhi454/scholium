"""Async database engine, session factory, and schema initialization."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from scholium_api.config import get_settings
from scholium_api.db.base import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def prepare_engine_url_and_args(raw_url: str) -> tuple[str, dict[str, object]]:
    """Normalize PostgreSQL URLs (Neon/Supabase sslmode) for asyncpg compatibility."""
    if raw_url.startswith("sqlite"):
        return raw_url, {"check_same_thread": False}

    parsed = urlparse(raw_url)
    query = parse_qs(parsed.query)
    connect_args: dict[str, object] = {}

    sslmode = (query.pop("sslmode", [None])[0] or "").lower()
    query.pop("channel_binding", None)
    if sslmode in {"require", "verify-ca", "verify-full"}:
        connect_args["ssl"] = "require"

    clean_query = urlencode({k: v[0] for k, v in query.items() if v})
    clean_url = urlunparse(parsed._replace(query=clean_query))
    return clean_url, connect_args


def get_engine() -> AsyncEngine:
    global _engine
    if _engine is None:
        settings = get_settings()
        settings.ensure_local_dirs()
        db_url, connect_args = prepare_engine_url_and_args(settings.database_url)
        _engine = create_async_engine(
            db_url,
            echo=settings.debug,
            connect_args=connect_args,
            pool_pre_ping=True,
        )
        if db_url.startswith("sqlite"):

            @event.listens_for(_engine.sync_engine, "connect")
            def _sqlite_pragmas(dbapi_conn, _rec) -> None:  # type: ignore[no-untyped-def]
                cur = dbapi_conn.cursor()
                cur.execute("PRAGMA foreign_keys=ON")
                cur.execute("PRAGMA journal_mode=WAL")
                cur.close()

    return _engine


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    global _session_factory
    if _session_factory is None:
        _session_factory = async_sessionmaker(
            bind=get_engine(),
            expire_on_commit=False,
            autoflush=False,
            autocommit=False,
        )
    return _session_factory


async def init_db() -> None:
    """Create tables and vector/FTS indexes (idempotent)."""
    import scholium_api.db.models  # noqa: F401

    engine = get_engine()
    settings = get_settings()
    async with engine.begin() as conn:
        if settings.is_postgres:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)
        if settings.is_postgres:
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw "
                    "ON document_chunks USING hnsw (embedding vector_cosine_ops)"
                )
            )
            await conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_chunks_content_tsv "
                    "ON document_chunks USING gin (to_tsvector('english', content))"
                )
            )


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


async def reset_db_state() -> None:
    global _engine, _session_factory
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _session_factory = None
