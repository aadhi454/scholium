"""Instructor Evidence Studio endpoints: generate, inspect with bboxes, edit, regenerate, publish."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from scholium_api.adapters.n8n import build_pack_published_payload, emit_n8n_event
from scholium_api.adapters.queue import enqueue_generate_pack
from scholium_api.adapters.rate_limit import RateLimiter
from scholium_api.auth.deps import (
    CurrentUser,
    DbSession,
    get_course_membership,
    require_course_instructor,
)
from scholium_api.config import get_settings
from scholium_api.db.base import new_uuid
from scholium_api.db.models import (
    ConflictReport,
    CourseMembership,
    Document,
    DocumentChunk,
    GenerationJob,
    PackSection,
    QuizQuestion,
    StudyPack,
)
from scholium_worker.tasks.generate_pack import run_regenerate_question_task

router = APIRouter(tags=["studio"])
_generate_limit = RateLimiter(max_requests=10, window_seconds=60, scope="pack_generate")


class GeneratePackRequest(BaseModel):
    module_name: str = Field(min_length=1, max_length=150)
    topic_query: str = Field(min_length=2, max_length=500)
    difficulty: Literal["Easy", "Medium", "Hard"] = "Medium"
    mcq_count: int = Field(default=4, ge=1, le=20)
    short_answer_count: int = Field(default=2, ge=0, le=10)
    document_ids: list[str] = Field(default_factory=list)


class GeneratePackAccepted(BaseModel):
    pack_id: str
    job_id: str
    status: str


class EvidenceChunkDTO(BaseModel):
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int
    section_title: str | None
    content: str
    bboxes: list[list[float]]


class PackSectionDTO(BaseModel):
    id: str
    position: int
    block_type: str
    title: str
    body_md: str
    cited_chunk_ids: list[str]
    verification_status: str
    verification_reason: str | None
    is_locked: bool


class QuizQuestionDTO(BaseModel):
    id: str
    position: int
    question_type: str
    difficulty: str
    prompt: str
    options: list[dict[str, str]]
    correct_answer: str
    explanation: str
    cited_chunk_ids: list[str]
    verification_status: str
    verification_reason: str | None
    distractor_flags: list[str]
    is_locked: bool
    evidence_chunks: dict[str, EvidenceChunkDTO] = Field(default_factory=dict)


class ConflictReportDTO(BaseModel):
    id: str
    topic: str
    description: str
    chunk_a_id: str
    chunk_b_id: str
    resolution_status: str
    instructor_note: str | None


class StudyPackDetailResponse(BaseModel):
    id: str
    course_id: str
    module_name: str
    title: str
    topic_query: str
    difficulty: str
    status: str
    insufficient_reason: str | None
    version: int
    published_at: datetime | None
    created_at: datetime
    sections: list[PackSectionDTO]
    questions: list[QuizQuestionDTO]
    conflicts: list[ConflictReportDTO]
    evidence_chunks: dict[str, EvidenceChunkDTO]


class StudyPackSummaryResponse(BaseModel):
    id: str
    course_id: str
    module_name: str
    title: str
    topic_query: str
    difficulty: str
    status: str
    version: int
    published_at: datetime | None
    created_at: datetime


class UpdateSectionRequest(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    body_md: str | None = Field(default=None, min_length=1)
    is_locked: bool | None = None


class UpdateQuestionRequest(BaseModel):
    prompt: str | None = Field(default=None, min_length=3)
    options: list[dict[str, str]] | None = None
    correct_answer: str | None = None
    explanation: str | None = None
    is_locked: bool | None = None


class RegenerateQuestionRequest(BaseModel):
    instruction: str = Field(default="", max_length=500)


class ResolveConflictRequest(BaseModel):
    resolution_status: Literal["resolved_a", "resolved_b", "clarified"]
    instructor_note: str = Field(min_length=2, max_length=1000)


async def _load_evidence_chunks(db: DbSession, chunk_ids: set[str]) -> dict[str, EvidenceChunkDTO]:
    if not chunk_ids:
        return {}
    stmt = (
        select(DocumentChunk, Document.filename)
        .join(Document, Document.id == DocumentChunk.document_id)
        .where(DocumentChunk.id.in_(list(chunk_ids)))
    )
    rows = (await db.execute(stmt)).all()
    return {
        ch.id: EvidenceChunkDTO(
            chunk_id=ch.id,
            document_id=ch.document_id,
            document_name=fname,
            page_number=ch.page_number,
            section_title=ch.section_title,
            content=ch.content,
            bboxes=ch.bboxes or [],
        )
        for ch, fname in rows
    }


@router.post(
    "/v1/courses/{course_id}/packs/generate",
    response_model=GeneratePackAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_generate_limit)],
)
async def generate_study_pack(
    course_id: str,
    payload: GeneratePackRequest,
    db: DbSession,
    _member: Annotated[CourseMembership, Depends(require_course_instructor)],
) -> GeneratePackAccepted:
    settings = get_settings()
    if not settings.ai_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"AI provider '{settings.llm_provider}' credentials are not configured.",
        )

    pack_id = new_uuid()
    job_id = new_uuid()
    pack = StudyPack(
        id=pack_id,
        course_id=course_id,
        module_name=payload.module_name.strip(),
        title=f"{payload.topic_query.strip()} — Generating",
        topic_query=payload.topic_query.strip(),
        difficulty=payload.difficulty,
        status="generating",
        source_document_ids=payload.document_ids,
    )
    job = GenerationJob(
        id=job_id,
        course_id=course_id,
        pack_id=pack_id,
        job_type="generate_pack",
        status="queued",
        progress_pct=5,
        current_stage="Queued for hybrid retrieval & synthesis",
    )
    db.add(pack)
    db.add(job)
    await db.commit()

    await enqueue_generate_pack(
        pack_id=pack_id,
        job_id=job_id,
        mcq_count=payload.mcq_count,
        short_answer_count=payload.short_answer_count,
    )
    return GeneratePackAccepted(pack_id=pack_id, job_id=job_id, status="generating")


@router.get("/v1/courses/{course_id}/packs", response_model=list[StudyPackSummaryResponse])
async def list_course_packs(
    course_id: str, user: CurrentUser, db: DbSession
) -> list[StudyPackSummaryResponse]:
    membership = await get_course_membership(course_id, user, db)
    stmt = select(StudyPack).where(StudyPack.course_id == course_id)
    if membership.role == "student":
        stmt = stmt.where(StudyPack.status == "published")
    stmt = stmt.order_by(StudyPack.created_at.desc())
    packs = (await db.scalars(stmt)).all()
    return [
        StudyPackSummaryResponse(
            id=p.id,
            course_id=p.course_id,
            module_name=p.module_name,
            title=p.title,
            topic_query=p.topic_query,
            difficulty=p.difficulty,
            status=p.status,
            version=p.version,
            published_at=p.published_at,
            created_at=p.created_at,
        )
        for p in packs
    ]


@router.get("/v1/packs/{pack_id}", response_model=StudyPackDetailResponse)
async def get_pack_for_studio(
    pack_id: str, user: CurrentUser, db: DbSession
) -> StudyPackDetailResponse:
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
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(
            status_code=403, detail="Instructor access required. Students must use /learn."
        )

    chunk_ids: set[str] = set()
    for sec in pack.sections:
        chunk_ids.update(sec.cited_chunk_ids or [])
    for q in pack.questions:
        chunk_ids.update(q.cited_chunk_ids or [])
    for c in pack.conflicts:
        chunk_ids.add(c.chunk_a_id)
        chunk_ids.add(c.chunk_b_id)

    evidence_map = await _load_evidence_chunks(db, chunk_ids)

    return StudyPackDetailResponse(
        id=pack.id,
        course_id=pack.course_id,
        module_name=pack.module_name,
        title=pack.title,
        topic_query=pack.topic_query,
        difficulty=pack.difficulty,
        status=pack.status,
        insufficient_reason=pack.insufficient_reason,
        version=pack.version,
        published_at=pack.published_at,
        created_at=pack.created_at,
        sections=[
            PackSectionDTO(
                id=s.id,
                position=s.position,
                block_type=s.block_type,
                title=s.title,
                body_md=s.body_md,
                cited_chunk_ids=list(s.cited_chunk_ids or []),
                verification_status=s.verification_status,
                verification_reason=s.verification_reason,
                is_locked=s.is_locked,
            )
            for s in pack.sections
        ],
        questions=[
            QuizQuestionDTO(
                id=q.id,
                position=q.position,
                question_type=q.question_type,
                difficulty=q.difficulty,
                prompt=q.prompt,
                options=list(q.options or []),
                correct_answer=q.correct_answer,
                explanation=q.explanation,
                cited_chunk_ids=list(q.cited_chunk_ids or []),
                verification_status=q.verification_status,
                verification_reason=q.verification_reason,
                distractor_flags=list(q.distractor_flags or []),
                is_locked=q.is_locked,
            )
            for q in pack.questions
        ],
        conflicts=[
            ConflictReportDTO(
                id=c.id,
                topic=c.topic,
                description=c.description,
                chunk_a_id=c.chunk_a_id,
                chunk_b_id=c.chunk_b_id,
                resolution_status=c.resolution_status,
                instructor_note=c.instructor_note,
            )
            for c in pack.conflicts
        ],
        evidence_chunks=evidence_map,
    )


@router.patch("/v1/packs/{pack_id}/sections/{section_id}", response_model=PackSectionDTO)
async def update_pack_section(
    pack_id: str,
    section_id: str,
    payload: UpdateSectionRequest,
    user: CurrentUser,
    db: DbSession,
) -> PackSectionDTO:
    sec = await db.get(PackSection, section_id)
    if sec is None or sec.pack_id != pack_id:
        raise HTTPException(status_code=404, detail="Section not found.")
    pack = await db.get(StudyPack, pack_id)
    assert pack is not None
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor permissions required.")

    if payload.title is not None:
        sec.title = payload.title.strip()
        sec.verification_status = "edited_by_human"
    if payload.body_md is not None:
        sec.body_md = payload.body_md.strip()
        sec.verification_status = "edited_by_human"
    if payload.is_locked is not None:
        sec.is_locked = payload.is_locked
    await db.commit()
    await db.refresh(sec)
    return PackSectionDTO(
        id=sec.id,
        position=sec.position,
        block_type=sec.block_type,
        title=sec.title,
        body_md=sec.body_md,
        cited_chunk_ids=list(sec.cited_chunk_ids or []),
        verification_status=sec.verification_status,
        verification_reason=sec.verification_reason,
        is_locked=sec.is_locked,
    )


@router.patch("/v1/packs/{pack_id}/questions/{question_id}", response_model=QuizQuestionDTO)
async def update_quiz_question(
    pack_id: str,
    question_id: str,
    payload: UpdateQuestionRequest,
    user: CurrentUser,
    db: DbSession,
) -> QuizQuestionDTO:
    q = await db.get(QuizQuestion, question_id)
    if q is None or q.pack_id != pack_id:
        raise HTTPException(status_code=404, detail="Question not found.")
    pack = await db.get(StudyPack, pack_id)
    assert pack is not None
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor permissions required.")

    edited = False
    if payload.prompt is not None:
        q.prompt = payload.prompt.strip()
        edited = True
    if payload.options is not None:
        if q.question_type == "mcq":
            if len(payload.options) != 4:
                raise HTTPException(
                    status_code=422, detail="MCQ questions must have exactly 4 options."
                )
            opt_ids = [str(o.get("id", "")).strip().upper() for o in payload.options]
            if opt_ids != ["A", "B", "C", "D"] or any(
                not str(o.get("text", "")).strip() for o in payload.options
            ):
                raise HTTPException(
                    status_code=422,
                    detail="MCQ options must have IDs A, B, C, D and non-empty text.",
                )
            q.options = [
                {"id": str(o["id"]).strip().upper(), "text": str(o["text"]).strip()}
                for o in payload.options
            ]
        else:
            q.options = payload.options
        edited = True
    if payload.correct_answer is not None:
        clean_ans = payload.correct_answer.strip()
        if q.question_type == "mcq":
            clean_ans = clean_ans.upper()
            if clean_ans not in {"A", "B", "C", "D"}:
                raise HTTPException(
                    status_code=422, detail="MCQ correct_answer must be A, B, C, or D."
                )
        elif not clean_ans:
            raise HTTPException(status_code=422, detail="Model answer must not be empty.")
        q.correct_answer = clean_ans
        edited = True
    if payload.explanation is not None:
        q.explanation = payload.explanation.strip()
        edited = True
    if edited:
        q.verification_status = "edited_by_human"
    if payload.is_locked is not None:
        q.is_locked = payload.is_locked
    await db.commit()
    await db.refresh(q)
    return QuizQuestionDTO(
        id=q.id,
        position=q.position,
        question_type=q.question_type,
        difficulty=q.difficulty,
        prompt=q.prompt,
        options=list(q.options or []),
        correct_answer=q.correct_answer,
        explanation=q.explanation,
        cited_chunk_ids=list(q.cited_chunk_ids or []),
        verification_status=q.verification_status,
        verification_reason=q.verification_reason,
        distractor_flags=list(q.distractor_flags or []),
        is_locked=q.is_locked,
    )


@router.post(
    "/v1/packs/{pack_id}/questions/{question_id}/regenerate", response_model=QuizQuestionDTO
)
async def regenerate_single_question(
    pack_id: str,
    question_id: str,
    payload: RegenerateQuestionRequest,
    user: CurrentUser,
    db: DbSession,
) -> QuizQuestionDTO:
    q = await db.get(QuizQuestion, question_id)
    if q is None or q.pack_id != pack_id:
        raise HTTPException(status_code=404, detail="Question not found.")
    pack = await db.get(StudyPack, pack_id)
    assert pack is not None
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor permissions required.")
    if q.is_locked:
        raise HTTPException(
            status_code=409, detail="Question is locked; unlock before regenerating."
        )

    updated = await run_regenerate_question_task(
        question_id=question_id,
        instruction=payload.instruction,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Question not found.")
    ev_map = await _load_evidence_chunks(db, set(updated.cited_chunk_ids or []))
    return QuizQuestionDTO(
        id=updated.id,
        position=updated.position,
        question_type=updated.question_type,
        difficulty=updated.difficulty,
        prompt=updated.prompt,
        options=list(updated.options or []),
        correct_answer=updated.correct_answer,
        explanation=updated.explanation,
        cited_chunk_ids=list(updated.cited_chunk_ids or []),
        verification_status=updated.verification_status,
        verification_reason=updated.verification_reason,
        distractor_flags=list(updated.distractor_flags or []),
        is_locked=updated.is_locked,
        evidence_chunks=ev_map,
    )


@router.patch("/v1/packs/{pack_id}/conflicts/{conflict_id}", response_model=ConflictReportDTO)
async def resolve_conflict(
    pack_id: str,
    conflict_id: str,
    payload: ResolveConflictRequest,
    user: CurrentUser,
    db: DbSession,
) -> ConflictReportDTO:
    conflict = await db.get(ConflictReport, conflict_id)
    if conflict is None or conflict.pack_id != pack_id:
        raise HTTPException(status_code=404, detail="Conflict report not found.")
    pack = await db.get(StudyPack, pack_id)
    assert pack is not None
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor permissions required.")

    conflict.resolution_status = payload.resolution_status
    conflict.instructor_note = payload.instructor_note.strip()
    await db.commit()
    await db.refresh(conflict)
    return ConflictReportDTO(
        id=conflict.id,
        topic=conflict.topic,
        description=conflict.description,
        chunk_a_id=conflict.chunk_a_id,
        chunk_b_id=conflict.chunk_b_id,
        resolution_status=conflict.resolution_status,
        instructor_note=conflict.instructor_note,
    )


@router.post("/v1/packs/{pack_id}/publish", response_model=StudyPackSummaryResponse)
async def publish_study_pack(
    pack_id: str, user: CurrentUser, db: DbSession
) -> StudyPackSummaryResponse:
    stmt = (
        select(StudyPack).options(selectinload(StudyPack.conflicts)).where(StudyPack.id == pack_id)
    )
    pack = await db.scalar(stmt)
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor permissions required.")
    if pack.status in {"generating", "insufficient_evidence", "failed"}:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot publish study pack in '{pack.status}' status.",
        )
    unresolved = [c for c in pack.conflicts if c.resolution_status == "unresolved"]
    if unresolved:
        raise HTTPException(
            status_code=409,
            detail=f"Resolve {len(unresolved)} detected cross-source conflict(s) before publishing.",
        )

    was_published = pack.status == "published"
    pack.status = "published"
    pack.published_at = datetime.now(UTC)
    pack.published_by = user.id
    if was_published:
        pack.version = pack.version + 1
    else:
        pack.version = max(1, pack.version)
    await db.commit()
    await db.refresh(pack)
    await emit_n8n_event(
        event_type="study_pack.published",
        payload=build_pack_published_payload(
            pack_id=pack.id,
            course_id=pack.course_id,
            module_name=pack.module_name,
            title=pack.title,
            version=pack.version,
            published_by=user.id,
            published_at=pack.published_at,
        ),
    )
    return StudyPackSummaryResponse(
        id=pack.id,
        course_id=pack.course_id,
        module_name=pack.module_name,
        title=pack.title,
        topic_query=pack.topic_query,
        difficulty=pack.difficulty,
        status=pack.status,
        version=pack.version,
        published_at=pack.published_at,
        created_at=pack.created_at,
    )
