"""Streamlit Cloud runtime bridge: st.secrets, persistent async loop, PDF bbox rendering, and services."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import secrets
import socket
import sys
import threading
from collections.abc import Coroutine
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pymupdf
import streamlit as st
from sqlalchemy import delete, select
from sqlalchemy.orm import selectinload

REPO_ROOT = Path(__file__).resolve().parents[1]


def ensure_monorepo_paths() -> None:
    for rel in ("apps/api", "apps/worker"):
        p = str(REPO_ROOT / rel)
        if p not in sys.path:
            sys.path.insert(0, p)


ensure_monorepo_paths()

from scholium_api.adapters.llm import AIConfigurationError, get_ai_provider  # noqa: E402
from scholium_api.adapters.n8n import (  # noqa: E402
    build_pack_published_payload,
    build_quiz_submitted_payload,
    emit_n8n_event,
)
from scholium_api.adapters.storage import get_storage_adapter  # noqa: E402
from scholium_api.auth.security import hash_password, verify_password  # noqa: E402
from scholium_api.config import get_settings, reset_settings_cache  # noqa: E402
from scholium_api.db.base import new_uuid  # noqa: E402
from scholium_api.db.models import (  # noqa: E402
    ConflictReport,
    Course,
    CourseMembership,
    Document,
    DocumentChunk,
    PackSection,
    QuizAttempt,
    QuizAttemptAnswer,
    QuizQuestion,
    StudyPack,
    User,
)
from scholium_api.db.session import get_session_factory, init_db, reset_db_state  # noqa: E402
from scholium_api.modules.corpus.retrieval import hybrid_retrieve  # noqa: E402
from scholium_worker.pipelines.chunker import chunk_pdf_with_geometry  # noqa: E402
from scholium_worker.pipelines.pdf_geometry import extract_pdf_with_geometry  # noqa: E402
from scholium_worker.pipelines.synthesizer import synthesize_study_pack  # noqa: E402
from scholium_worker.pipelines.verifier import (  # noqa: E402
    detect_cross_source_conflicts,
    verify_pack_parallel,
)
from scholium_worker.tasks.generate_pack import run_regenerate_question_task  # noqa: E402

_MANAGED_SECRET_KEYS = {
    "APP_ENV",
    "DATABASE_URL",
    "STORAGE_BACKEND",
    "LOCAL_STORAGE_DIR",
    "S3_ENDPOINT_URL",
    "S3_BUCKET",
    "S3_ACCESS_KEY",
    "S3_SECRET_KEY",
    "S3_REGION",
    "JWT_SECRET_KEY",
    "LLM_PROVIDER",
    "GOOGLE_API_KEY",
    "GEMINI_MODEL",
    "GEMINI_EMBEDDING_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
    "OPENAI_EMBEDDING_MODEL",
    "QUEUE_BACKEND",
    "REDIS_URL",
    "RETRIEVAL_MIN_SCORE",
    "ALLOW_EPHEMERAL_LOCAL",
    "N8N_WEBHOOK_URL",
    "N8N_WEBHOOK_SECRET",
    "N8N_INGEST_TOKEN",
    "MASTERY_ALERT_THRESHOLD_PCT",
}


def bootstrap_secrets_into_env() -> None:
    """Safely bridge Streamlit st.secrets into process env without logging or crashing if absent."""
    try:
        raw_secrets = dict(st.secrets)
    except Exception:
        raw_secrets = {}

    flattened: dict[str, str] = {}
    for k, v in raw_secrets.items():
        if isinstance(v, dict):
            for sub_k, sub_v in v.items():
                if sub_v is not None:
                    flattened[str(sub_k).upper()] = str(sub_v)
        elif v is not None:
            flattened[str(k).upper()] = str(v)

    changed = False
    for key in _MANAGED_SECRET_KEYS:
        val = flattened.get(key)
        if val is not None and val.strip() and os.environ.get(key) != val:
            os.environ[key] = val
            changed = True

    if changed:
        reset_settings_cache()


class _AsyncBridge:
    """Persistent single background event loop so asyncpg pools stay bound to one loop."""

    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def run[T](self, coro: Coroutine[Any, Any, T]) -> T:
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=180)


@st.cache_resource
def get_async_bridge() -> _AsyncBridge:
    return _AsyncBridge()


def run_async[T](coro: Coroutine[Any, Any, T]) -> T:
    return get_async_bridge().run(coro)


_PLACEHOLDER_MARKERS = (
    "your-neon-or-supabase-host",
    "ep-example.",
    "<account>",
    "your-gemini-api-key",
    "your-openai-api-key",
    "your-s3-access-key",
    "your-s3-secret-key",
    "replace-with-48-byte",
    "dev-only-change",
)


def _looks_like_placeholder(value: str | None) -> bool:
    if not value:
        return False
    lowered = value.strip().lower()
    return any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


@st.cache_resource
def _init_schema_for_fingerprint(_db_fingerprint: str) -> bool:
    run_async(init_db())
    return True


def ensure_schema_initialized() -> bool:
    bootstrap_secrets_into_env()
    cfg = get_settings()
    fingerprint = hashlib.sha256(cfg.database_url.encode("utf-8")).hexdigest()
    return _init_schema_for_fingerprint(fingerprint)


def reset_db_connections() -> None:
    """Clear cached settings/engines and cached schema init so updated secrets take effect."""
    _init_schema_for_fingerprint.clear()
    with contextlib.suppress(Exception):
        run_async(reset_db_state())
    reset_settings_cache()


def is_streamlit_cloud_runtime() -> bool:
    return bool(
        os.environ.get("STREAMLIT_SHARING_MODE")
        or os.environ.get("STREAMLIT_CLOUD")
        or Path("/mount/src").exists()
    )


def probe_database_connectivity() -> dict[str, Any]:
    """Safely check DATABASE_URL placeholder status and DNS resolution without exposing secrets."""
    bootstrap_secrets_into_env()
    is_cloud = is_streamlit_cloud_runtime()
    try:
        cfg = get_settings()
    except Exception as exc:
        return {
            "ok": False,
            "hostname": None,
            "reason": f"Invalid runtime configuration ({type(exc).__name__}). Verify `DATABASE_URL`, `STORAGE_BACKEND`, and `JWT_SECRET_KEY` in App Settings -> Secrets.",
        }

    if not cfg.is_postgres:
        return {"ok": True, "hostname": "sqlite-local", "reason": None}

    if _looks_like_placeholder(cfg.database_url):
        return {
            "ok": False,
            "hostname": None,
            "reason": "`DATABASE_URL` still uses a template placeholder host. Replace it with your live Neon or Supabase PostgreSQL connection string.",
        }

    parsed = urlparse(cfg.database_url)
    host = parsed.hostname or ""
    port = parsed.port or 5432
    if not host:
        return {
            "ok": False,
            "hostname": None,
            "reason": "`DATABASE_URL` is missing a database hostname.",
        }

    if is_cloud and host.startswith("db.") and host.endswith(".supabase.co"):
        try:
            socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            return {
                "ok": False,
                "hostname": host,
                "reason": (
                    f"Supabase direct host `{host}` is IPv6-only and unreachable from Streamlit Community Cloud's IPv4 runtime. "
                    "In Supabase Dashboard -> Connect, copy the **Session Pooler** (or Transaction Pooler) IPv4 URL "
                    "(`aws-0-<region>.pooler.supabase.com`) and update `DATABASE_URL` in App Settings -> Secrets."
                ),
            }

    try:
        socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return {
            "ok": False,
            "hostname": host,
            "reason": (
                f"DNS resolution failed for database host `{host}` (`socket.gaierror`). "
                "Verify the host in `DATABASE_URL` in App Settings -> Secrets (and if using Supabase, use the IPv4 Pooler host)."
            ),
        }

    return {"ok": True, "hostname": host, "reason": None}


def get_runtime_diagnostics() -> dict[str, Any]:
    bootstrap_secrets_into_env()
    is_cloud = is_streamlit_cloud_runtime()
    try:
        cfg = get_settings()
    except Exception as exc:
        return {
            "is_cloud": is_cloud,
            "config_error": f"Configuration validation error ({type(exc).__name__}). Check App Settings -> Secrets.",
            "postgres_persistent": False,
            "storage_persistent": False,
            "llm_provider": os.environ.get("LLM_PROVIDER", "gemini"),
            "ai_configured": False,
            "ephemeral_allowed": os.environ.get("ALLOW_EPHEMERAL_LOCAL", "").lower() == "true",
            "placeholders_detected": [],
        }

    placeholders: list[str] = []
    if _looks_like_placeholder(cfg.database_url):
        placeholders.append("DATABASE_URL")
    if (
        _looks_like_placeholder(cfg.s3_endpoint_url)
        or _looks_like_placeholder(cfg.s3_access_key)
        or (cfg.s3_secret_key and _looks_like_placeholder(cfg.s3_secret_key.get_secret_value()))
    ):
        placeholders.append("S3 credentials")
    if _looks_like_placeholder(cfg.jwt_secret_key.get_secret_value()):
        placeholders.append("JWT_SECRET_KEY")
    ai_key = (
        cfg.google_api_key.get_secret_value()
        if cfg.llm_provider == "gemini" and cfg.google_api_key
        else (
            cfg.openai_api_key.get_secret_value()
            if cfg.llm_provider == "openai" and cfg.openai_api_key
            else None
        )
    )
    if _looks_like_placeholder(ai_key):
        placeholders.append(f"{cfg.llm_provider.upper()} API key")

    return {
        "is_cloud": is_cloud,
        "config_error": None,
        "postgres_persistent": cfg.is_postgres and not _looks_like_placeholder(cfg.database_url),
        "storage_persistent": cfg.storage_backend == "s3" and "S3 credentials" not in placeholders,
        "llm_provider": cfg.llm_provider,
        "ai_configured": cfg.ai_configured
        and f"{cfg.llm_provider.upper()} API key" not in placeholders,
        "ephemeral_allowed": os.environ.get("ALLOW_EPHEMERAL_LOCAL", "").lower() == "true",
        "placeholders_detected": placeholders,
    }


@st.cache_data(max_entries=64, show_spinner=False)
def render_pdf_page_png(
    pdf_bytes: bytes,
    page_number: int,
    bboxes: tuple[tuple[float, ...], ...],
    dpi: int = 140,
) -> bytes:
    """Render one PDF page with translucent amber bounding-box highlights as PNG bytes."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    try:
        idx = max(0, min(page_number - 1, doc.page_count - 1))
        page = doc[idx]
        pw, ph = float(page.rect.width), float(page.rect.height)
        for rect_coords in bboxes:
            if len(rect_coords) != 4:
                continue
            x0, y0, x1, y1 = rect_coords
            rect = pymupdf.Rect(x0 * pw, y0 * ph, x1 * pw, y1 * ph)
            page.draw_rect(
                rect,
                color=(0.85, 0.47, 0.02),
                fill=(0.98, 0.78, 0.12),
                fill_opacity=0.35,
                width=1.2,
            )
        pix = page.get_pixmap(dpi=dpi)
        return pix.tobytes("png")
    finally:
        doc.close()


@st.cache_data(max_entries=16, show_spinner=False)
def fetch_pdf_bytes_cached(document_id: str, s3_key: str) -> bytes:
    """Cache raw PDF bytes in memory briefly so clicking citations across pages is instant."""
    storage = get_storage_adapter(get_settings())
    return run_async(storage.get_bytes(s3_key))


# ------------------------------------------------------------------ Auth & Courses
async def svc_register(
    *, email: str, full_name: str, password: str, default_role: str
) -> dict[str, str]:
    clean_email = email.strip().lower()
    factory = get_session_factory()
    async with factory() as db:
        existing = await db.scalar(select(User).where(User.email == clean_email))
        if existing is not None:
            raise ValueError("An account with this email already exists.")
        user = User(
            email=clean_email,
            full_name=full_name.strip(),
            password_hash=hash_password(password),
            default_role=default_role,
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "default_role": user.default_role,
        }


async def svc_login(*, email: str, password: str) -> dict[str, str]:
    clean_email = email.strip().lower()
    factory = get_session_factory()
    async with factory() as db:
        user = await db.scalar(select(User).where(User.email == clean_email))
        if user is None or not verify_password(password, user.password_hash):
            raise ValueError("Invalid email or password.")
        return {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "default_role": user.default_role,
        }


async def svc_list_courses(user_id: str) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as db:
        stmt = (
            select(Course, CourseMembership.role)
            .join(CourseMembership, CourseMembership.course_id == Course.id)
            .where(CourseMembership.user_id == user_id)
            .order_by(Course.created_at.desc())
        )
        rows = (await db.execute(stmt)).all()
        return [
            {
                "id": c.id,
                "title": c.title,
                "code": c.code,
                "description": c.description,
                "invite_code": c.invite_code if role in {"instructor", "ta"} else "",
                "role": role,
            }
            for c, role in rows
        ]


async def svc_create_course(
    *, user_id: str, title: str, code: str, description: str
) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as db:
        user = await db.get(User, user_id)
        if not user or user.default_role == "student":
            raise ValueError("Only instructor accounts can create courses.")
        invite = secrets.token_urlsafe(6).upper()[:8]
        course = Course(
            title=title.strip(),
            code=code.strip().upper(),
            description=description.strip(),
            invite_code=invite,
            owner_id=user_id,
        )
        db.add(course)
        await db.flush()
        db.add(CourseMembership(course_id=course.id, user_id=user_id, role="instructor"))
        await db.commit()
        return {
            "id": course.id,
            "title": course.title,
            "code": course.code,
            "description": course.description,
            "invite_code": course.invite_code,
            "role": "instructor",
        }


async def svc_join_course(*, user_id: str, invite_code: str) -> dict[str, Any]:
    code = invite_code.strip().upper()
    factory = get_session_factory()
    async with factory() as db:
        course = await db.scalar(select(Course).where(Course.invite_code == code))
        if course is None:
            raise ValueError("Invalid course invite code.")
        existing = await db.scalar(
            select(CourseMembership).where(
                CourseMembership.course_id == course.id,
                CourseMembership.user_id == user_id,
            )
        )
        if existing is None:
            existing = CourseMembership(course_id=course.id, user_id=user_id, role="student")
            db.add(existing)
            await db.commit()
        return {
            "id": course.id,
            "title": course.title,
            "code": course.code,
            "description": course.description,
            "invite_code": course.invite_code if existing.role in {"instructor", "ta"} else "",
            "role": existing.role,
        }


# ------------------------------------------------------------------ Corpus & Search
async def svc_list_documents(course_id: str) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as db:
        docs = (
            await db.scalars(
                select(Document)
                .where(Document.course_id == course_id)
                .order_by(Document.created_at.desc())
            )
        ).all()
        return [
            {
                "id": d.id,
                "filename": d.filename,
                "module_name": d.module_name,
                "s3_key": d.s3_key,
                "page_count": d.page_count,
                "chunk_count": d.chunk_count,
                "empty_pages": list(d.empty_pages or []),
                "image_only_pages": list(d.image_only_pages or []),
                "sections": list(d.sections or []),
                "status": d.status,
                "error_message": d.error_message,
            }
            for d in docs
        ]


async def svc_upload_and_ingest_pdf(
    *, course_id: str, filename: str, raw_bytes: bytes, module_name: str
) -> dict[str, Any]:
    cfg = get_settings()
    if not cfg.ai_configured:
        raise AIConfigurationError(
            f"AI provider '{cfg.llm_provider}' key is not configured in Secrets."
        )

    extracted = extract_pdf_with_geometry(
        raw_bytes, filename=filename, max_upload_mb=cfg.max_upload_mb
    )
    geo_chunks = chunk_pdf_with_geometry(
        extracted, chunk_size=cfg.chunk_size, chunk_overlap=cfg.chunk_overlap
    )
    if not geo_chunks:
        raise ValueError("No indexable text chunks produced from PDF.")

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    factory = get_session_factory()
    async with factory() as db:
        existing = await db.scalar(
            select(Document).where(Document.course_id == course_id, Document.sha256 == sha256)
        )
        if existing is not None and existing.status == "ready":
            return {
                "document_id": existing.id,
                "duplicate": True,
                "chunk_count": existing.chunk_count,
            }

    ai_provider = get_ai_provider(cfg)
    vectors = await ai_provider.embed_documents([c.content for c in geo_chunks])

    doc_id = new_uuid()
    s3_key = f"courses/{course_id}/documents/{doc_id}.pdf"
    storage = get_storage_adapter(cfg)
    await storage.put_bytes(s3_key, raw_bytes, content_type="application/pdf")

    try:
        async with factory() as db:
            failed = await db.scalar(
                select(Document).where(
                    Document.course_id == course_id,
                    Document.sha256 == sha256,
                    Document.status == "failed",
                )
            )
            if failed:
                await db.delete(failed)
                await db.flush()

            doc = Document(
                id=doc_id,
                course_id=course_id,
                module_name=module_name.strip() or "General",
                filename=filename,
                s3_key=s3_key,
                sha256=sha256,
                file_size_bytes=len(raw_bytes),
                page_count=extracted.page_count,
                chunk_count=len(geo_chunks),
                empty_pages=list(extracted.empty_pages),
                image_only_pages=list(extracted.image_only_pages),
                sections=list(extracted.sections),
                status="ready",
            )
            db.add(doc)
            await db.flush()

            for ch, vec in zip(geo_chunks, vectors, strict=True):
                db.add(
                    DocumentChunk(
                        document_id=doc_id,
                        course_id=course_id,
                        page_number=ch.page_number,
                        chunk_index=ch.chunk_index,
                        section_title=ch.section_title,
                        content=ch.content,
                        bboxes=ch.bboxes,
                        embedding=vec,
                    )
                )
            await db.commit()
    except Exception:
        await storage.delete_object(s3_key)
        raise

    return {"document_id": doc_id, "duplicate": False, "chunk_count": len(geo_chunks)}


async def svc_delete_document(document_id: str) -> None:
    factory = get_session_factory()
    async with factory() as db:
        doc = await db.get(Document, document_id)
        if not doc:
            return
        s3_key = doc.s3_key
        await db.execute(delete(DocumentChunk).where(DocumentChunk.document_id == document_id))
        await db.delete(doc)
        await db.commit()
    await get_storage_adapter(get_settings()).delete_object(s3_key)


async def svc_hybrid_search(*, course_id: str, query: str) -> dict[str, Any]:
    cfg = get_settings()
    ai_provider = get_ai_provider(cfg)
    factory = get_session_factory()
    async with factory() as db:
        res = await hybrid_retrieve(
            db, ai_provider=ai_provider, course_id=course_id, query=query, settings=cfg
        )
        return {
            "sufficient_evidence": res.sufficient_evidence,
            "reason": res.reason,
            "chunks": [
                {
                    "chunk_id": c.chunk_id,
                    "document_id": c.document_id,
                    "document_name": c.document_name,
                    "page_number": c.page_number,
                    "section_title": c.section_title,
                    "content": c.content,
                    "bboxes": c.bboxes,
                    "combined_score": c.combined_score,
                }
                for c in res.chunks
            ],
        }


# ------------------------------------------------------------------ Studio & Packs
async def svc_generate_study_pack(
    *,
    course_id: str,
    module_name: str,
    topic_query: str,
    difficulty: str,
    mcq_count: int,
    short_answer_count: int,
    document_ids: list[str],
) -> dict[str, Any]:
    cfg = get_settings()
    ai_provider = get_ai_provider(cfg)
    factory = get_session_factory()

    async with factory() as db:
        retrieval = await hybrid_retrieve(
            db,
            ai_provider=ai_provider,
            course_id=course_id,
            query=topic_query,
            document_ids=document_ids or None,
            settings=cfg,
        )

    pack_id = new_uuid()
    if not retrieval.sufficient_evidence:
        async with factory() as db:
            db.add(
                StudyPack(
                    id=pack_id,
                    course_id=course_id,
                    module_name=module_name.strip(),
                    title=f"{topic_query.strip()} (Insufficient Evidence)",
                    topic_query=topic_query.strip(),
                    difficulty=difficulty,
                    status="insufficient_evidence",
                    insufficient_reason=retrieval.reason,
                    source_document_ids=document_ids,
                )
            )
            await db.commit()
        return {"pack_id": pack_id, "status": "insufficient_evidence", "reason": retrieval.reason}

    synthesized = await synthesize_study_pack(
        ai_provider=ai_provider,
        topic_query=topic_query,
        difficulty=difficulty,
        mcq_count=mcq_count,
        short_answer_count=short_answer_count,
        chunks=retrieval.chunks,
    )
    sec_verdicts, q_verdicts = await verify_pack_parallel(
        ai_provider, synthesized.sections, synthesized.questions, retrieval.chunks
    )
    conflicts = await detect_cross_source_conflicts(ai_provider, retrieval.chunks)

    async with factory() as db:
        db.add(
            StudyPack(
                id=pack_id,
                course_id=course_id,
                module_name=module_name.strip(),
                title=synthesized.title,
                topic_query=topic_query.strip(),
                difficulty=difficulty,
                status="draft",
                source_document_ids=document_ids,
            )
        )
        await db.flush()
        for pos, (sec, v) in enumerate(
            zip(synthesized.sections, sec_verdicts, strict=True), start=1
        ):
            db.add(
                PackSection(
                    pack_id=pack_id,
                    position=pos,
                    block_type=sec.block_type,
                    title=sec.title,
                    body_md=sec.body_md,
                    cited_chunk_ids=sec.cited_chunk_ids,
                    verification_status=v.status,
                    verification_reason=v.reason,
                )
            )
        for pos, (q, (v, flags)) in enumerate(
            zip(synthesized.questions, q_verdicts, strict=True), start=1
        ):
            db.add(
                QuizQuestion(
                    pack_id=pack_id,
                    position=pos,
                    question_type=q.question_type,
                    difficulty=q.difficulty,
                    prompt=q.prompt,
                    options=[o.model_dump() for o in q.options],
                    correct_answer=q.correct_answer,
                    explanation=q.explanation,
                    cited_chunk_ids=q.cited_chunk_ids,
                    verification_status=v.status,
                    verification_reason=v.reason,
                    distractor_flags=flags,
                )
            )
        for c in conflicts:
            db.add(
                ConflictReport(
                    pack_id=pack_id,
                    topic=c.topic,
                    description=c.description,
                    chunk_a_id=c.chunk_a_id,
                    chunk_b_id=c.chunk_b_id,
                )
            )
        await db.commit()

    return {"pack_id": pack_id, "status": "draft", "reason": None}


async def svc_list_packs(course_id: str, *, published_only: bool) -> list[dict[str, Any]]:
    factory = get_session_factory()
    async with factory() as db:
        stmt = select(StudyPack).where(StudyPack.course_id == course_id)
        if published_only:
            stmt = stmt.where(StudyPack.status == "published")
        stmt = stmt.order_by(StudyPack.created_at.desc())
        packs = (await db.scalars(stmt)).all()
        return [
            {
                "id": p.id,
                "module_name": p.module_name,
                "title": p.title,
                "difficulty": p.difficulty,
                "status": p.status,
                "version": p.version,
                "insufficient_reason": p.insufficient_reason,
            }
            for p in packs
        ]


async def svc_get_pack_detail(pack_id: str, *, student_view: bool = False) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as db:
        stmt = (
            select(StudyPack)
            .options(
                selectinload(StudyPack.sections),
                selectinload(StudyPack.questions),
                selectinload(StudyPack.conflicts),
            )
            .where(StudyPack.id == pack_id)
        )
        pack = await db.scalar(stmt)
        if not pack:
            raise ValueError("Study pack not found.")
        if student_view and pack.status != "published":
            raise ValueError("Study pack is not published.")

        chunk_ids: set[str] = set()
        for s in pack.sections:
            chunk_ids.update(s.cited_chunk_ids or [])
        if not student_view:
            for q in pack.questions:
                chunk_ids.update(q.cited_chunk_ids or [])
            for c in pack.conflicts:
                chunk_ids.add(c.chunk_a_id)
                chunk_ids.add(c.chunk_b_id)

        evidence_map: dict[str, dict[str, Any]] = {}
        if chunk_ids:
            rows = (
                await db.execute(
                    select(DocumentChunk, Document.filename, Document.s3_key)
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(DocumentChunk.id.in_(list(chunk_ids)))
                )
            ).all()
            for ch, fname, s3_key in rows:
                evidence_map[ch.id] = {
                    "chunk_id": ch.id,
                    "document_id": ch.document_id,
                    "document_name": fname,
                    "s3_key": s3_key,
                    "page_number": ch.page_number,
                    "section_title": ch.section_title,
                    "content": ch.content,
                    "bboxes": ch.bboxes or [],
                }

        return {
            "id": pack.id,
            "course_id": pack.course_id,
            "module_name": pack.module_name,
            "title": pack.title,
            "difficulty": pack.difficulty,
            "status": pack.status,
            "version": pack.version,
            "insufficient_reason": pack.insufficient_reason,
            "sections": [
                {
                    "id": s.id,
                    "position": s.position,
                    "block_type": s.block_type,
                    "title": s.title,
                    "body_md": s.body_md,
                    "cited_chunk_ids": list(s.cited_chunk_ids or []),
                    "verification_status": s.verification_status,
                    "verification_reason": s.verification_reason,
                    "is_locked": s.is_locked,
                }
                for s in pack.sections
            ],
            "questions": [
                {
                    "id": q.id,
                    "position": q.position,
                    "question_type": q.question_type,
                    "difficulty": q.difficulty,
                    "prompt": q.prompt,
                    "options": list(q.options or []),
                    **(
                        {}
                        if student_view
                        else {
                            "correct_answer": q.correct_answer,
                            "explanation": q.explanation,
                            "cited_chunk_ids": list(q.cited_chunk_ids or []),
                            "verification_status": q.verification_status,
                            "verification_reason": q.verification_reason,
                            "distractor_flags": list(q.distractor_flags or []),
                            "is_locked": q.is_locked,
                        }
                    ),
                }
                for q in pack.questions
            ],
            "conflicts": []
            if student_view
            else [
                {
                    "id": c.id,
                    "topic": c.topic,
                    "description": c.description,
                    "chunk_a_id": c.chunk_a_id,
                    "chunk_b_id": c.chunk_b_id,
                    "resolution_status": c.resolution_status,
                    "instructor_note": c.instructor_note,
                }
                for c in pack.conflicts
            ],
            "evidence_chunks": evidence_map,
        }


async def svc_update_section(*, section_id: str, title: str, body_md: str, is_locked: bool) -> None:
    factory = get_session_factory()
    async with factory() as db:
        sec = await db.get(PackSection, section_id)
        if not sec:
            raise ValueError("Section not found.")
        sec.title = title.strip()
        sec.body_md = body_md.strip()
        sec.is_locked = is_locked
        sec.verification_status = "edited_by_human"
        await db.commit()


async def svc_update_question(
    *,
    question_id: str,
    prompt: str,
    options: list[dict[str, str]],
    correct_answer: str,
    explanation: str,
    is_locked: bool,
) -> None:
    factory = get_session_factory()
    async with factory() as db:
        q = await db.get(QuizQuestion, question_id)
        if not q:
            raise ValueError("Question not found.")
        clean_ans = correct_answer.strip()
        if q.question_type == "mcq":
            clean_ans = clean_ans.upper()
            if clean_ans not in {"A", "B", "C", "D"}:
                raise ValueError("MCQ correct answer must be A, B, C, or D.")
        q.prompt = prompt.strip()
        q.options = options
        q.correct_answer = clean_ans
        q.explanation = explanation.strip()
        q.is_locked = is_locked
        q.verification_status = "edited_by_human"
        await db.commit()


async def svc_regenerate_question(*, question_id: str, instruction: str) -> None:
    await run_regenerate_question_task(question_id=question_id, instruction=instruction)


async def svc_resolve_conflict(
    *, conflict_id: str, resolution_status: str, instructor_note: str
) -> None:
    factory = get_session_factory()
    async with factory() as db:
        c = await db.get(ConflictReport, conflict_id)
        if not c:
            raise ValueError("Conflict not found.")
        c.resolution_status = resolution_status
        c.instructor_note = instructor_note.strip() or f"Marked {resolution_status}"
        await db.commit()


def get_n8n_integration_status() -> dict[str, Any]:
    bootstrap_secrets_into_env()
    cfg = get_settings()
    return {
        "webhook_configured": bool(cfg.n8n_webhook_url),
        "webhook_hmac_signing": bool(cfg.n8n_webhook_secret),
        "inbound_token_configured": bool(cfg.n8n_ingest_token),
        "mastery_alert_threshold_pct": cfg.mastery_alert_threshold_pct,
    }


async def svc_trigger_n8n_ping(
    *, user_email: str, note: str, webhook_url_override: str | None = None
) -> dict[str, Any]:
    return await emit_n8n_event(
        event_type="scholium.ping",
        payload={"triggered_by": user_email, "note": note},
        webhook_url_override=webhook_url_override or None,
    )


async def svc_publish_pack(
    *, pack_id: str, user_id: str, webhook_url_override: str | None = None
) -> int:
    factory = get_session_factory()
    async with factory() as db:
        pack = await db.scalar(
            select(StudyPack)
            .options(selectinload(StudyPack.conflicts))
            .where(StudyPack.id == pack_id)
        )
        if not pack:
            raise ValueError("Study pack not found.")
        unresolved = [c for c in pack.conflicts if c.resolution_status == "unresolved"]
        if unresolved:
            raise ValueError(f"Resolve {len(unresolved)} conflict(s) before publishing.")
        was_pub = pack.status == "published"
        pack.status = "published"
        pack.published_at = datetime.now(UTC)
        pack.published_by = user_id
        pack.version = pack.version + 1 if was_pub else max(1, pack.version)
        await db.commit()
        await emit_n8n_event(
            event_type="study_pack.published",
            payload=build_pack_published_payload(
                pack_id=pack.id,
                course_id=pack.course_id,
                module_name=pack.module_name,
                title=pack.title,
                version=pack.version,
                published_by=user_id,
                published_at=pack.published_at,
            ),
            webhook_url_override=webhook_url_override or None,
        )
        return pack.version


# ------------------------------------------------------------------ Student Attempts & Analytics
async def svc_get_or_start_attempt(
    *, pack_id: str, student_id: str, force_new: bool = False
) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as db:
        if not force_new:
            latest = await db.scalar(
                select(QuizAttempt)
                .options(selectinload(QuizAttempt.answers))
                .where(QuizAttempt.pack_id == pack_id, QuizAttempt.student_id == student_id)
                .order_by(QuizAttempt.created_at.desc())
            )
            if latest:
                return await _serialize_attempt(latest, db)

        att = QuizAttempt(pack_id=pack_id, student_id=student_id, status="in_progress")
        db.add(att)
        await db.commit()
        await db.refresh(att)
        return {
            "attempt_id": att.id,
            "status": att.status,
            "score": None,
            "max_score": 0.0,
            "saved_answers": {},
            "results": [],
        }


async def svc_submit_attempt(
    *,
    attempt_id: str,
    student_id: str,
    answers: dict[str, str],
    webhook_url_override: str | None = None,
) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as db:
        att = await db.scalar(
            select(QuizAttempt)
            .options(selectinload(QuizAttempt.answers))
            .where(QuizAttempt.id == attempt_id, QuizAttempt.student_id == student_id)
        )
        if not att:
            raise ValueError("Attempt not found.")

        questions = (
            await db.scalars(
                select(QuizQuestion)
                .where(QuizQuestion.pack_id == att.pack_id)
                .order_by(QuizQuestion.position)
            )
        ).all()

        if att.status == "in_progress":
            existing_map = {a.question_id: a for a in att.answers}
            mcq_score = 0.0
            mcq_total = 0.0
            weak_qs: list[dict[str, Any]] = []
            for q in questions:
                resp_val = answers.get(q.id, "").strip()
                is_corr: bool | None = None
                pts = 0.0
                if q.question_type == "mcq":
                    mcq_total += 1.0
                    is_corr = resp_val.upper() == q.correct_answer.strip().upper()
                    pts = 1.0 if is_corr else 0.0
                    mcq_score += pts
                    if not is_corr:
                        weak_qs.append(
                            {
                                "question_id": q.id,
                                "position": q.position,
                                "prompt": q.prompt,
                                "cited_chunk_ids": list(q.cited_chunk_ids or []),
                            }
                        )
                if q.id in existing_map:
                    row = existing_map[q.id]
                    row.response_text = resp_val
                    row.is_correct = is_corr
                    row.points_awarded = pts
                else:
                    db.add(
                        QuizAttemptAnswer(
                            attempt_id=att.id,
                            question_id=q.id,
                            response_text=resp_val,
                            is_correct=is_corr,
                            points_awarded=pts,
                        )
                    )
            att.status = "submitted"
            att.score = mcq_score
            att.max_score = mcq_total
            att.submitted_at = datetime.now(UTC)
            await db.commit()
            await db.refresh(att)
            cfg = get_settings()
            await emit_n8n_event(
                event_type="quiz.submitted",
                payload=build_quiz_submitted_payload(
                    attempt_id=att.id,
                    pack_id=att.pack_id,
                    student_id=att.student_id,
                    score=mcq_score,
                    max_score=mcq_total,
                    threshold_pct=cfg.mastery_alert_threshold_pct,
                    weak_questions=weak_qs,
                ),
                webhook_url_override=webhook_url_override or None,
            )
            att = await db.scalar(
                select(QuizAttempt)
                .options(selectinload(QuizAttempt.answers))
                .where(QuizAttempt.id == attempt_id)
            )
            assert att is not None

        return await _serialize_attempt(att, db)


async def _serialize_attempt(att: QuizAttempt, db: Any) -> dict[str, Any]:
    saved = {a.question_id: a.response_text for a in att.answers}
    if att.status != "submitted":
        return {
            "attempt_id": att.id,
            "status": att.status,
            "score": None,
            "max_score": 0.0,
            "saved_answers": saved,
            "results": [],
        }

    questions = (
        await db.scalars(
            select(QuizQuestion)
            .where(QuizQuestion.pack_id == att.pack_id)
            .order_by(QuizQuestion.position)
        )
    ).all()
    ans_map = {a.question_id: a for a in att.answers}
    results = []
    for q in questions:
        a = ans_map.get(q.id)
        results.append(
            {
                "question_id": q.id,
                "position": q.position,
                "question_type": q.question_type,
                "prompt": q.prompt,
                "student_response": a.response_text if a else "",
                "correct_answer": q.correct_answer,
                "is_correct": a.is_correct if a else None,
                "explanation": q.explanation,
                "cited_chunk_ids": list(q.cited_chunk_ids or []),
            }
        )
    return {
        "attempt_id": att.id,
        "status": att.status,
        "score": att.score,
        "max_score": att.max_score,
        "saved_answers": saved,
        "results": results,
    }


async def svc_get_analytics(pack_id: str) -> dict[str, Any]:
    factory = get_session_factory()
    async with factory() as db:
        pack = await db.scalar(
            select(StudyPack)
            .options(selectinload(StudyPack.questions))
            .where(StudyPack.id == pack_id)
        )
        if not pack:
            raise ValueError("Study pack not found.")
        attempts = (
            await db.scalars(
                select(QuizAttempt)
                .options(selectinload(QuizAttempt.answers))
                .where(QuizAttempt.pack_id == pack_id, QuizAttempt.status == "submitted")
            )
        ).all()

        cids = {cid for q in pack.questions for cid in (q.cited_chunk_ids or [])}
        ev_map: dict[str, tuple[str, int, str]] = {}
        if cids:
            rows = (
                await db.execute(
                    select(
                        DocumentChunk.id,
                        Document.filename,
                        DocumentChunk.page_number,
                        DocumentChunk.section_title,
                    )
                    .join(Document, Document.id == DocumentChunk.document_id)
                    .where(DocumentChunk.id.in_(list(cids)))
                )
            ).all()
            for cid, fname, pnum, sec in rows:
                ev_map[cid] = (fname, pnum, sec or "General")

        avg_pct = 0.0
        if attempts:
            pcts = [(a.score or 0.0) / a.max_score * 100.0 for a in attempts if a.max_score > 0]
            avg_pct = round(sum(pcts) / len(pcts), 1) if pcts else 0.0

        ans_by_q: dict[str, list[QuizAttemptAnswer]] = {}
        for att in attempts:
            for ans in att.answers:
                ans_by_q.setdefault(ans.question_id, []).append(ans)

        concept_buckets: dict[tuple[str, int, str], dict[str, int]] = {}
        q_breakdown = []
        for q in pack.questions:
            q_ans = ans_by_q.get(q.id, [])
            dist: dict[str, int] = {}
            corr = 0
            tot = 0
            for a in q_ans:
                if q.question_type == "mcq":
                    k = (a.response_text or "(blank)").strip()
                    dist[k] = dist.get(k, 0) + 1
                    tot += 1
                    if a.is_correct:
                        corr += 1
            q_acc = round(corr / tot * 100.0, 1) if tot > 0 else None
            q_breakdown.append(
                {
                    "position": q.position,
                    "question_type": q.question_type,
                    "prompt": q.prompt,
                    "accuracy_pct": q_acc,
                    "option_distribution": dist,
                }
            )
            if q.question_type == "mcq":
                for cid in q.cited_chunk_ids or []:
                    meta = ev_map.get(cid)
                    if not meta:
                        continue
                    b = concept_buckets.setdefault(meta, {"corr": 0, "tot": 0})
                    b["corr"] += corr
                    b["tot"] += tot

        gaps = [
            {
                "document_name": doc_n,
                "page_number": pnum,
                "section_title": sec,
                "accuracy_pct": round(vals["corr"] / vals["tot"] * 100.0, 1)
                if vals["tot"]
                else 0.0,
                "attempts_count": vals["tot"],
            }
            for (doc_n, pnum, sec), vals in concept_buckets.items()
        ]
        gaps.sort(key=lambda g: g["accuracy_pct"])
        return {
            "total_submitted_attempts": len(attempts),
            "average_mcq_score_pct": avg_pct,
            "concept_gaps": gaps,
            "question_breakdown": q_breakdown,
        }
