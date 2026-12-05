"""n8n automation endpoints: status, signed ping tests, inbound PDF ingestion, and mastery digests."""

from __future__ import annotations

import base64
import binascii
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from scholium_api.adapters.n8n import emit_n8n_event, verify_n8n_inbound_token
from scholium_api.auth.deps import CurrentUser, DbSession
from scholium_api.config import get_settings
from scholium_api.db.models import Course, DocumentChunk, QuizAttempt, QuizQuestion, StudyPack
from scholium_api.modules.corpus.router import DocumentUploadAccepted, validate_and_queue_pdf

router = APIRouter(prefix="/v1/integrations/n8n", tags=["integrations"])


class N8nStatusResponse(BaseModel):
    webhook_configured: bool
    webhook_hmac_signing: bool
    inbound_token_configured: bool
    mastery_alert_threshold_pct: float


class N8nTestRequest(BaseModel):
    webhook_url_override: str | None = Field(default=None, max_length=500)
    note: str = Field(default="Live ping from Scholium Studio", max_length=240)


class N8nInboundPdfRequest(BaseModel):
    course_id: str
    module_name: str = Field(default="External Sync", max_length=150)
    filename: str = Field(min_length=5, max_length=255)
    pdf_base64: str


class N8nDigestGapItem(BaseModel):
    pack_id: str
    pack_title: str
    document_name: str
    page_number: int
    section_title: str
    accuracy_pct: float
    attempts_count: int


class N8nMasteryDigestResponse(BaseModel):
    course_id: str
    course_code: str
    course_title: str
    published_pack_count: int
    submitted_attempts_count: int
    threshold_pct: float
    flagged_gaps: list[N8nDigestGapItem]


def _require_automation_token(token: str | None) -> None:
    if not verify_n8n_inbound_token(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Scholium-Automation-Token.",
        )


@router.get("/status", response_model=N8nStatusResponse)
async def get_n8n_status(_user: CurrentUser) -> N8nStatusResponse:
    cfg = get_settings()
    return N8nStatusResponse(
        webhook_configured=bool(cfg.n8n_webhook_url),
        webhook_hmac_signing=bool(cfg.n8n_webhook_secret),
        inbound_token_configured=bool(cfg.n8n_ingest_token),
        mastery_alert_threshold_pct=cfg.mastery_alert_threshold_pct,
    )


@router.post("/test-webhook")
async def trigger_test_webhook(body: N8nTestRequest, user: CurrentUser) -> dict[str, object]:
    """Emit a test scholium.ping event to n8n (HMAC-signed when N8N_WEBHOOK_SECRET is set)."""
    return await emit_n8n_event(
        event_type="scholium.ping",
        payload={
            "triggered_by": user.email,
            "role": user.default_role,
            "note": body.note,
        },
        webhook_url_override=body.webhook_url_override,
    )


@router.post(
    "/ingest-pdf",
    response_model=DocumentUploadAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def n8n_inbound_ingest_pdf(
    body: N8nInboundPdfRequest,
    response: Response,
    db: DbSession,
    x_scholium_automation_token: Annotated[str | None, Header()] = None,
) -> DocumentUploadAccepted:
    """Inbound endpoint allowing an n8n workflow (e.g. Drive/Email) to push a PDF into a course."""
    _require_automation_token(x_scholium_automation_token)
    course = await db.get(Course, body.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found.")

    try:
        raw_bytes = base64.b64decode(body.pdf_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=400, detail="Invalid base64 PDF payload.") from exc

    accepted, http_status = await validate_and_queue_pdf(
        course_id=course.id,
        filename=body.filename,
        data=raw_bytes,
        module_name=body.module_name,
        db=db,
    )
    response.status_code = http_status
    return accepted


@router.get("/courses/{course_id}/mastery-digest", response_model=N8nMasteryDigestResponse)
async def n8n_course_mastery_digest(
    course_id: str,
    db: DbSession,
    x_scholium_automation_token: Annotated[str | None, Header()] = None,
) -> N8nMasteryDigestResponse:
    """Return page-grounded mastery gaps below threshold for scheduled n8n digest workflows."""
    _require_automation_token(x_scholium_automation_token)
    cfg = get_settings()
    course = await db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="Course not found.")

    packs = (
        await db.scalars(
            select(StudyPack)
            .options(selectinload(StudyPack.questions))
            .where(StudyPack.course_id == course_id, StudyPack.status == "published")
        )
    ).all()

    pack_ids = [p.id for p in packs]
    attempts = (
        (
            await db.scalars(
                select(QuizAttempt)
                .options(selectinload(QuizAttempt.answers))
                .where(QuizAttempt.pack_id.in_(pack_ids), QuizAttempt.status == "submitted")
            )
        ).all()
        if pack_ids
        else []
    )

    chunk_ids: set[str] = set()
    q_by_id: dict[str, tuple[StudyPack, QuizQuestion]] = {}
    for p in packs:
        for q in p.questions:
            if q.question_type == "mcq":
                q_by_id[q.id] = (p, q)
                chunk_ids.update(q.cited_chunk_ids or [])

    chunks = (
        (
            await db.scalars(
                select(DocumentChunk)
                .options(selectinload(DocumentChunk.document))
                .where(DocumentChunk.id.in_(chunk_ids))
            )
        ).all()
        if chunk_ids
        else []
    )
    chunk_map = {c.id: c for c in chunks}

    buckets: dict[tuple[str, str, str, int, str], list[bool]] = {}
    for att in attempts:
        for ans in att.answers:
            if ans.question_id not in q_by_id or ans.is_correct is None:
                continue
            p, q = q_by_id[ans.question_id]
            for cid in q.cited_chunk_ids or []:
                chunk = chunk_map.get(cid)
                if not chunk:
                    continue
                doc_name = chunk.document.filename if chunk.document else "Course Document"
                key = (
                    p.id,
                    p.title,
                    doc_name,
                    chunk.page_number,
                    chunk.section_title or "General",
                )
                buckets.setdefault(key, []).append(bool(ans.is_correct))

    flagged: list[N8nDigestGapItem] = []
    for (pid, ptitle, dname, pnum, stitle), results in buckets.items():
        acc = round((sum(1 for r in results if r) / len(results)) * 100.0, 1)
        if acc <= cfg.mastery_alert_threshold_pct:
            flagged.append(
                N8nDigestGapItem(
                    pack_id=pid,
                    pack_title=ptitle,
                    document_name=dname,
                    page_number=pnum,
                    section_title=stitle,
                    accuracy_pct=acc,
                    attempts_count=len(results),
                )
            )
    flagged.sort(key=lambda item: item.accuracy_pct)

    return N8nMasteryDigestResponse(
        course_id=course.id,
        course_code=course.code,
        course_title=course.title,
        published_pack_count=len(packs),
        submitted_attempts_count=len(attempts),
        threshold_pct=cfg.mastery_alert_threshold_pct,
        flagged_gaps=flagged,
    )
