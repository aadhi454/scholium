"""Background worker task: Hybrid retrieval -> Study Pack synthesis -> Parallel verification."""

from __future__ import annotations

import logging

from scholium_api.adapters.llm import get_ai_provider
from scholium_api.config import get_settings
from scholium_api.db.models import ConflictReport, PackSection, QuizQuestion, StudyPack
from scholium_api.db.session import get_session_factory
from scholium_api.modules.corpus.retrieval import hybrid_retrieve
from scholium_worker.pipelines.synthesizer import regenerate_question, synthesize_study_pack
from scholium_worker.pipelines.verifier import (
    detect_cross_source_conflicts,
    verify_pack_parallel,
    verify_question,
)
from scholium_worker.tasks.ingest_pdf import _emit_progress

logger = logging.getLogger(__name__)


async def run_generate_pack_task(
    ctx: dict,  # noqa: ARG001
    *,
    pack_id: str,
    job_id: str,
    mcq_count: int,
    short_answer_count: int,
) -> None:
    settings = get_settings()
    factory = get_session_factory()

    try:
        async with factory() as session:
            pack = await session.get(StudyPack, pack_id)
            if not pack:
                await _emit_progress(
                    job_id,
                    status="failed",
                    progress_pct=100,
                    stage="Failed",
                    error="StudyPack not found",
                )
                return
            course_id = pack.course_id
            topic_query = pack.topic_query
            difficulty = pack.difficulty
            doc_ids = list(pack.source_document_ids or []) or None

        await _emit_progress(
            job_id,
            status="running",
            progress_pct=20,
            stage="Running hybrid vector + lexical search",
        )
        ai_provider = get_ai_provider(settings)
        async with factory() as session:
            retrieval = await hybrid_retrieve(
                session,
                ai_provider=ai_provider,
                course_id=course_id,
                query=topic_query,
                document_ids=doc_ids,
                settings=settings,
            )

        if not retrieval.sufficient_evidence:
            async with factory() as session:
                pack = await session.get(StudyPack, pack_id)
                if pack:
                    pack.status = "insufficient_evidence"
                    pack.insufficient_reason = retrieval.reason
                    await session.commit()
            await _emit_progress(
                job_id,
                status="completed",
                progress_pct=100,
                stage="Insufficient evidence in course corpus",
            )
            return

        await _emit_progress(
            job_id,
            status="running",
            progress_pct=45,
            stage=f"Synthesizing notes & questions from {len(retrieval.chunks)} passages",
        )
        synthesized = await synthesize_study_pack(
            ai_provider=ai_provider,
            topic_query=topic_query,
            difficulty=difficulty,
            mcq_count=mcq_count,
            short_answer_count=short_answer_count,
            chunks=retrieval.chunks,
        )

        await _emit_progress(
            job_id,
            status="running",
            progress_pct=75,
            stage=f"Verifying {len(synthesized.sections)} sections & {len(synthesized.questions)} questions in parallel",
        )
        sec_verdicts, q_verdicts = await verify_pack_parallel(
            ai_provider,
            synthesized.sections,
            synthesized.questions,
            retrieval.chunks,
        )
        conflicts = await detect_cross_source_conflicts(ai_provider, retrieval.chunks)

        await _emit_progress(
            job_id, status="running", progress_pct=92, stage="Saving verified draft"
        )
        async with factory() as session:
            pack = await session.get(StudyPack, pack_id)
            if not pack:
                return
            pack.title = synthesized.title
            pack.status = "draft"

            for pos, (sec, verdict) in enumerate(
                zip(synthesized.sections, sec_verdicts, strict=True), start=1
            ):
                session.add(
                    PackSection(
                        pack_id=pack_id,
                        position=pos,
                        block_type=sec.block_type,
                        title=sec.title,
                        body_md=sec.body_md,
                        cited_chunk_ids=sec.cited_chunk_ids,
                        verification_status=verdict.status,
                        verification_reason=verdict.reason,
                    )
                )

            for pos, (q, (verdict, flags)) in enumerate(
                zip(synthesized.questions, q_verdicts, strict=True), start=1
            ):
                session.add(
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
                        verification_status=verdict.status,
                        verification_reason=verdict.reason,
                        distractor_flags=flags,
                    )
                )

            for conflict in conflicts:
                session.add(
                    ConflictReport(
                        pack_id=pack_id,
                        topic=conflict.topic,
                        description=conflict.description,
                        chunk_a_id=conflict.chunk_a_id,
                        chunk_b_id=conflict.chunk_b_id,
                    )
                )
            await session.commit()

        await _emit_progress(job_id, status="completed", progress_pct=100, stage="Ready for review")
    except Exception as exc:
        logger.exception("Study pack generation failed for %s", pack_id)
        async with factory() as session:
            pack = await session.get(StudyPack, pack_id)
            if pack:
                pack.status = "failed"
                pack.insufficient_reason = str(exc)[:1500]
                await session.commit()
        await _emit_progress(
            job_id, status="failed", progress_pct=100, stage="Generation failed", error=str(exc)
        )


async def run_regenerate_question_task(
    *,
    question_id: str,
    instruction: str,
) -> QuizQuestion | None:
    """Surgical synchronous-await regeneration for one question in the Studio."""
    settings = get_settings()
    ai_provider = get_ai_provider(settings)
    factory = get_session_factory()

    async with factory() as session:
        question = await session.get(QuizQuestion, question_id)
        if not question:
            return None
        pack = await session.get(StudyPack, question.pack_id)
        if not pack:
            return None
        retrieval = await hybrid_retrieve(
            session,
            ai_provider=ai_provider,
            course_id=pack.course_id,
            query=f"{pack.topic_query} {question.prompt}",
            document_ids=list(pack.source_document_ids or []) or None,
            settings=settings,
        )
        if not retrieval.chunks:
            return question

        updated = await regenerate_question(
            ai_provider=ai_provider,
            existing_prompt=question.prompt,
            question_type=question.question_type,
            difficulty=question.difficulty,
            instruction=instruction,
            chunks=retrieval.chunks,
        )
        verdict, flags = await verify_question(
            ai_provider,
            updated,
            {c.chunk_id: c for c in retrieval.chunks},
        )
        question.prompt = updated.prompt
        question.options = [o.model_dump() for o in updated.options]
        question.correct_answer = updated.correct_answer
        question.explanation = updated.explanation
        question.cited_chunk_ids = updated.cited_chunk_ids
        question.verification_status = verdict.status
        question.verification_reason = verdict.reason
        question.distractor_flags = flags
        await session.commit()
        await session.refresh(question)
        return question
