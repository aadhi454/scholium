"""Student learning, server-graded quiz attempts, and instructor concept-gap analytics."""

from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from scholium_api.adapters.n8n import build_quiz_submitted_payload, emit_n8n_event
from scholium_api.auth.deps import CurrentUser, DbSession, get_course_membership
from scholium_api.config import get_settings
from scholium_api.db.models import QuizAttempt, QuizAttemptAnswer, QuizQuestion, StudyPack
from scholium_api.modules.studio.router import EvidenceChunkDTO, _load_evidence_chunks

router = APIRouter(tags=["assessments"])


class StudentSectionDTO(BaseModel):
    id: str
    position: int
    block_type: str
    title: str
    body_md: str
    cited_chunk_ids: list[str]


class StudentQuestionDTO(BaseModel):
    """Strictly omits correct_answer and explanation during active learning/attempts."""

    id: str
    position: int
    question_type: str
    difficulty: str
    prompt: str
    options: list[dict[str, str]]


class StudentLearnPackResponse(BaseModel):
    id: str
    course_id: str
    module_name: str
    title: str
    difficulty: str
    published_at: datetime | None
    sections: list[StudentSectionDTO]
    questions: list[StudentQuestionDTO]
    evidence_chunks: dict[str, EvidenceChunkDTO]


class AttemptStartResponse(BaseModel):
    attempt_id: str
    pack_id: str
    status: str
    saved_answers: dict[str, str]


class SaveAnswersRequest(BaseModel):
    answers: dict[str, str]


class GradedQuestionResult(BaseModel):
    question_id: str
    position: int
    question_type: str
    prompt: str
    student_response: str
    correct_answer: str
    is_correct: bool | None
    explanation: str
    cited_chunk_ids: list[str]


class AttemptDetailResponse(BaseModel):
    attempt_id: str
    pack_id: str
    status: str
    score: float | None
    max_score: float
    submitted_at: datetime | None
    saved_answers: dict[str, str]
    results: list[GradedQuestionResult]
    evidence_chunks: dict[str, EvidenceChunkDTO]


class ConceptGapMetric(BaseModel):
    document_name: str
    page_number: int
    section_title: str
    question_count: int
    attempts_count: int
    accuracy_pct: float


class QuestionAnalyticItem(BaseModel):
    question_id: str
    position: int
    prompt: str
    question_type: str
    accuracy_pct: float | None
    option_distribution: dict[str, int]


class PackAnalyticsResponse(BaseModel):
    pack_id: str
    total_submitted_attempts: int
    average_mcq_score_pct: float
    concept_gaps: list[ConceptGapMetric]
    question_breakdown: list[QuestionAnalyticItem]


@router.get("/v1/packs/{pack_id}/learn", response_model=StudentLearnPackResponse)
async def get_published_pack_for_student(
    pack_id: str, user: CurrentUser, db: DbSession
) -> StudentLearnPackResponse:
    stmt = (
        select(StudyPack)
        .options(selectinload(StudyPack.sections), selectinload(StudyPack.questions))
        .where(StudyPack.id == pack_id)
    )
    pack = await db.scalar(stmt)
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    await get_course_membership(pack.course_id, user, db)
    if pack.status != "published":
        raise HTTPException(status_code=403, detail="This study pack has not been published yet.")

    sec_chunk_ids: set[str] = set()
    for s in pack.sections:
        sec_chunk_ids.update(s.cited_chunk_ids or [])
    evidence_map = await _load_evidence_chunks(db, sec_chunk_ids)

    return StudentLearnPackResponse(
        id=pack.id,
        course_id=pack.course_id,
        module_name=pack.module_name,
        title=pack.title,
        difficulty=pack.difficulty,
        published_at=pack.published_at,
        sections=[
            StudentSectionDTO(
                id=s.id,
                position=s.position,
                block_type=s.block_type,
                title=s.title,
                body_md=s.body_md,
                cited_chunk_ids=list(s.cited_chunk_ids or []),
            )
            for s in pack.sections
        ],
        questions=[
            StudentQuestionDTO(
                id=q.id,
                position=q.position,
                question_type=q.question_type,
                difficulty=q.difficulty,
                prompt=q.prompt,
                options=list(q.options or []),
            )
            for q in pack.questions
        ],
        evidence_chunks=evidence_map,
    )


@router.post("/v1/packs/{pack_id}/attempts", response_model=AttemptStartResponse)
async def start_or_resume_attempt(
    pack_id: str,
    user: CurrentUser,
    db: DbSession,
    force_new: bool = False,
) -> AttemptStartResponse:
    pack = await db.get(StudyPack, pack_id)
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    await get_course_membership(pack.course_id, user, db)
    if pack.status != "published":
        raise HTTPException(status_code=403, detail="Cannot start attempt on unpublished pack.")

    existing = await db.scalar(
        select(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .where(
            QuizAttempt.pack_id == pack_id,
            QuizAttempt.student_id == user.id,
            QuizAttempt.status == "in_progress",
        )
        .order_by(QuizAttempt.created_at.desc())
    )
    if existing and not force_new:
        return AttemptStartResponse(
            attempt_id=existing.id,
            pack_id=pack_id,
            status=existing.status,
            saved_answers={a.question_id: a.response_text for a in existing.answers},
        )

    attempt = QuizAttempt(pack_id=pack_id, student_id=user.id, status="in_progress")
    db.add(attempt)
    await db.commit()
    await db.refresh(attempt)
    return AttemptStartResponse(
        attempt_id=attempt.id,
        pack_id=pack_id,
        status=attempt.status,
        saved_answers={},
    )


@router.get("/v1/packs/{pack_id}/my-latest-attempt", response_model=AttemptDetailResponse | None)
async def get_my_latest_attempt(
    pack_id: str, user: CurrentUser, db: DbSession
) -> AttemptDetailResponse | None:
    pack = await db.get(StudyPack, pack_id)
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    await get_course_membership(pack.course_id, user, db)

    latest = await db.scalar(
        select(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .where(QuizAttempt.pack_id == pack_id, QuizAttempt.student_id == user.id)
        .order_by(QuizAttempt.created_at.desc())
    )
    if latest is None:
        return None
    questions = (
        await db.scalars(
            select(QuizQuestion)
            .where(QuizQuestion.pack_id == pack_id)
            .order_by(QuizQuestion.position)
        )
    ).all()
    return await _build_attempt_detail(latest, questions, db)


@router.put("/v1/attempts/{attempt_id}/answers")
async def save_attempt_answers(
    attempt_id: str,
    payload: SaveAnswersRequest,
    user: CurrentUser,
    db: DbSession,
) -> dict[str, object]:
    attempt = await db.scalar(
        select(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .where(QuizAttempt.id == attempt_id)
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    if attempt.student_id != user.id:
        raise HTTPException(status_code=403, detail="Cannot modify another student's attempt.")
    if attempt.status != "in_progress":
        raise HTTPException(status_code=409, detail="Attempt has already been submitted.")

    existing_map = {a.question_id: a for a in attempt.answers}
    valid_q_ids = set(
        (
            await db.scalars(select(QuizQuestion.id).where(QuizQuestion.pack_id == attempt.pack_id))
        ).all()
    )

    for q_id, resp_text in payload.answers.items():
        if q_id not in valid_q_ids:
            continue
        if q_id in existing_map:
            existing_map[q_id].response_text = resp_text
        else:
            db.add(
                QuizAttemptAnswer(
                    attempt_id=attempt_id,
                    question_id=q_id,
                    response_text=resp_text,
                )
            )
    await db.commit()
    return {"saved": True, "attempt_id": attempt_id}


@router.post("/v1/attempts/{attempt_id}/submit", response_model=AttemptDetailResponse)
async def submit_attempt(
    attempt_id: str, user: CurrentUser, db: DbSession
) -> AttemptDetailResponse:
    attempt = await db.scalar(
        select(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .where(QuizAttempt.id == attempt_id)
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    if attempt.student_id != user.id:
        raise HTTPException(status_code=403, detail="Forbidden.")

    questions = (
        await db.scalars(
            select(QuizQuestion)
            .where(QuizQuestion.pack_id == attempt.pack_id)
            .order_by(QuizQuestion.position)
        )
    ).all()

    ans_map = {a.question_id: a for a in attempt.answers}

    if attempt.status == "in_progress":
        mcq_score = 0.0
        mcq_total = 0.0
        for q in questions:
            ans_row = ans_map.get(q.id)
            student_resp = (ans_row.response_text if ans_row else "").strip()
            if q.question_type == "mcq":
                mcq_total += 1.0
                correct = student_resp.upper() == q.correct_answer.strip().upper()
                pts = 1.0 if correct else 0.0
                mcq_score += pts
                if ans_row:
                    ans_row.is_correct = correct
                    ans_row.points_awarded = pts
                else:
                    new_row = QuizAttemptAnswer(
                        attempt_id=attempt.id,
                        question_id=q.id,
                        response_text="",
                        is_correct=False,
                        points_awarded=0.0,
                    )
                    db.add(new_row)
                    ans_map[q.id] = new_row
            else:
                if ans_row:
                    ans_row.is_correct = None
                    ans_row.points_awarded = 0.0

        attempt.status = "submitted"
        attempt.score = mcq_score
        attempt.max_score = mcq_total
        attempt.submitted_at = datetime.now(UTC)
        await db.commit()
        await db.refresh(attempt)

        weak_qs = [
            {
                "question_id": q.id,
                "position": q.position,
                "prompt": q.prompt,
                "cited_chunk_ids": list(q.cited_chunk_ids or []),
            }
            for q in questions
            if q.question_type == "mcq"
            and ans_map.get(q.id) is not None
            and ans_map[q.id].is_correct is False
        ]
        cfg = get_settings()
        await emit_n8n_event(
            event_type="quiz.submitted",
            payload=build_quiz_submitted_payload(
                attempt_id=attempt.id,
                pack_id=attempt.pack_id,
                student_id=attempt.student_id,
                score=mcq_score,
                max_score=mcq_total,
                threshold_pct=cfg.mastery_alert_threshold_pct,
                weak_questions=weak_qs,
            ),
        )

    return await _build_attempt_detail(attempt, questions, db)


@router.get("/v1/attempts/{attempt_id}", response_model=AttemptDetailResponse)
async def get_attempt(attempt_id: str, user: CurrentUser, db: DbSession) -> AttemptDetailResponse:
    attempt = await db.scalar(
        select(QuizAttempt)
        .options(selectinload(QuizAttempt.answers))
        .where(QuizAttempt.id == attempt_id)
    )
    if attempt is None:
        raise HTTPException(status_code=404, detail="Attempt not found.")
    if attempt.student_id != user.id:
        pack = await db.get(StudyPack, attempt.pack_id)
        if pack:
            membership = await get_course_membership(pack.course_id, user, db)
            if membership.role not in {"instructor", "ta"}:
                raise HTTPException(status_code=403, detail="Forbidden.")
        else:
            raise HTTPException(status_code=403, detail="Forbidden.")

    questions = (
        await db.scalars(
            select(QuizQuestion)
            .where(QuizQuestion.pack_id == attempt.pack_id)
            .order_by(QuizQuestion.position)
        )
    ).all()
    return await _build_attempt_detail(attempt, questions, db)


async def _build_attempt_detail(
    attempt: QuizAttempt,
    questions: list[QuizQuestion] | object,
    db: DbSession,
) -> AttemptDetailResponse:
    q_list = list(questions)  # type: ignore[arg-type]
    ans_map = {a.question_id: a for a in attempt.answers}
    saved = {a.question_id: a.response_text for a in attempt.answers}

    if attempt.status != "submitted":
        return AttemptDetailResponse(
            attempt_id=attempt.id,
            pack_id=attempt.pack_id,
            status=attempt.status,
            score=None,
            max_score=0.0,
            submitted_at=None,
            saved_answers=saved,
            results=[],
            evidence_chunks={},
        )

    chunk_ids: set[str] = set()
    results: list[GradedQuestionResult] = []
    for q in q_list:
        chunk_ids.update(q.cited_chunk_ids or [])
        ans = ans_map.get(q.id)
        results.append(
            GradedQuestionResult(
                question_id=q.id,
                position=q.position,
                question_type=q.question_type,
                prompt=q.prompt,
                student_response=ans.response_text if ans else "",
                correct_answer=q.correct_answer,
                is_correct=ans.is_correct if ans else None,
                explanation=q.explanation,
                cited_chunk_ids=list(q.cited_chunk_ids or []),
            )
        )
    evidence_map = await _load_evidence_chunks(db, chunk_ids)
    return AttemptDetailResponse(
        attempt_id=attempt.id,
        pack_id=attempt.pack_id,
        status=attempt.status,
        score=attempt.score,
        max_score=attempt.max_score,
        submitted_at=attempt.submitted_at,
        saved_answers=saved,
        results=results,
        evidence_chunks=evidence_map,
    )


@router.get("/v1/packs/{pack_id}/analytics", response_model=PackAnalyticsResponse)
async def get_pack_analytics(
    pack_id: str, user: CurrentUser, db: DbSession
) -> PackAnalyticsResponse:
    """Aggregate student quiz performance back to source textbook pages & sections."""
    pack = await db.scalar(
        select(StudyPack).options(selectinload(StudyPack.questions)).where(StudyPack.id == pack_id)
    )
    if pack is None:
        raise HTTPException(status_code=404, detail="Study pack not found.")
    membership = await get_course_membership(pack.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor role required.")

    attempts = (
        await db.scalars(
            select(QuizAttempt)
            .options(selectinload(QuizAttempt.answers))
            .where(QuizAttempt.pack_id == pack_id, QuizAttempt.status == "submitted")
        )
    ).all()

    all_cids: set[str] = set()
    for q in pack.questions:
        all_cids.update(q.cited_chunk_ids or [])
    evidence_map = await _load_evidence_chunks(db, all_cids)

    avg_pct = 0.0
    if attempts:
        pcts = [(a.score or 0.0) / a.max_score * 100.0 for a in attempts if a.max_score > 0]
        avg_pct = round(sum(pcts) / len(pcts), 1) if pcts else 0.0

    # Per-question stats & distractor distribution
    answers_by_q: dict[str, list[QuizAttemptAnswer]] = {}
    for att in attempts:
        for ans in att.answers:
            answers_by_q.setdefault(ans.question_id, []).append(ans)

    q_breakdown: list[QuestionAnalyticItem] = []
    # Aggregate accuracy by (doc_name, page_number, section_title)
    concept_buckets: dict[tuple[str, int, str], dict[str, object]] = {}

    for q in pack.questions:
        q_ans = answers_by_q.get(q.id, [])
        dist: dict[str, int] = {}
        correct_count = 0
        graded_count = 0
        for a in q_ans:
            resp_key = (a.response_text or "(blank)").strip()
            if q.question_type == "mcq":
                dist[resp_key] = dist.get(resp_key, 0) + 1
                graded_count += 1
                if a.is_correct:
                    correct_count += 1

        q_acc = round((correct_count / graded_count) * 100.0, 1) if graded_count > 0 else None
        q_breakdown.append(
            QuestionAnalyticItem(
                question_id=q.id,
                position=q.position,
                prompt=q.prompt,
                question_type=q.question_type,
                accuracy_pct=q_acc,
                option_distribution=dist,
            )
        )

        if q.question_type == "mcq":
            for cid in q.cited_chunk_ids or []:
                ev = evidence_map.get(cid)
                if not ev:
                    continue
                key = (ev.document_name, ev.page_number, ev.section_title or "General")
                bucket = concept_buckets.setdefault(key, {"q_ids": set(), "correct": 0, "total": 0})
                bucket["q_ids"].add(q.id)  # type: ignore[attr-defined]
                bucket["correct"] = int(bucket["correct"]) + correct_count  # type: ignore[arg-type]
                bucket["total"] = int(bucket["total"]) + graded_count  # type: ignore[arg-type]

    gaps: list[ConceptGapMetric] = []
    for (doc_name, page_num, sec_title), data in concept_buckets.items():
        tot = int(data["total"])  # type: ignore[arg-type]
        corr = int(data["correct"])  # type: ignore[arg-type]
        acc = round((corr / tot) * 100.0, 1) if tot > 0 else 0.0
        gaps.append(
            ConceptGapMetric(
                document_name=doc_name,
                page_number=page_num,
                section_title=sec_title,
                question_count=len(data["q_ids"]),  # type: ignore[arg-type]
                attempts_count=tot,
                accuracy_pct=acc,
            )
        )
    gaps.sort(key=lambda g: g.accuracy_pct)

    return PackAnalyticsResponse(
        pack_id=pack_id,
        total_submitted_attempts=len(attempts),
        average_mcq_score_pct=avg_pct,
        concept_gaps=gaps,
        question_breakdown=q_breakdown,
    )
