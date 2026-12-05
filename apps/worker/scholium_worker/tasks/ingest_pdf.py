"""Background worker task: PDF geometry extraction, chunking, embedding, and DB indexing."""

from __future__ import annotations

import logging

from sqlalchemy import delete

from scholium_api.adapters.events import get_event_bus
from scholium_api.adapters.llm import get_ai_provider
from scholium_api.adapters.storage import get_storage_adapter
from scholium_api.config import get_settings
from scholium_api.db.models import Document, DocumentChunk, GenerationJob
from scholium_api.db.session import get_session_factory
from scholium_worker.pipelines.chunker import chunk_pdf_with_geometry
from scholium_worker.pipelines.pdf_geometry import PDFValidationError, extract_pdf_with_geometry

logger = logging.getLogger(__name__)


async def _emit_progress(
    job_id: str,
    *,
    status: str,
    progress_pct: int,
    stage: str,
    error: str | None = None,
) -> None:
    factory = get_session_factory()
    async with factory() as session:
        job = await session.get(GenerationJob, job_id)
        if job:
            job.status = status
            job.progress_pct = progress_pct
            job.current_stage = stage
            job.error_message = error
            await session.commit()
    await get_event_bus().publish(
        job_id,
        {
            "job_id": job_id,
            "status": status,
            "progress_pct": progress_pct,
            "current_stage": stage,
            "error_message": error,
        },
    )


async def run_ingest_pdf_task(ctx: dict, document_id: str, job_id: str) -> None:  # noqa: ARG001
    settings = get_settings()
    storage = get_storage_adapter(settings)
    factory = get_session_factory()

    try:
        await _emit_progress(
            job_id, status="running", progress_pct=15, stage="Loading PDF from storage"
        )
        async with factory() as session:
            doc = await session.get(Document, document_id)
            if not doc:
                await _emit_progress(
                    job_id,
                    status="failed",
                    progress_pct=100,
                    stage="Failed",
                    error="Document not found",
                )
                return
            doc.status = "processing"
            await session.commit()
            s3_key = doc.s3_key
            filename = doc.filename
            course_id = doc.course_id

        raw_bytes = await storage.get_bytes(s3_key)
        await _emit_progress(
            job_id, status="running", progress_pct=35, stage="Extracting pages & bounding boxes"
        )
        extracted = extract_pdf_with_geometry(
            raw_bytes, filename=filename, max_upload_mb=settings.max_upload_mb
        )
        geo_chunks = chunk_pdf_with_geometry(
            extracted,
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
        )
        if not geo_chunks:
            raise PDFValidationError("No indexable text chunks produced from PDF.")

        await _emit_progress(
            job_id,
            status="running",
            progress_pct=65,
            stage=f"Embedding {len(geo_chunks)} page-bound chunks",
        )
        ai_provider = get_ai_provider(settings)
        vectors = await ai_provider.embed_documents([c.content for c in geo_chunks])

        await _emit_progress(
            job_id, status="running", progress_pct=85, stage="Indexing into database"
        )
        async with factory() as session:
            doc = await session.get(Document, document_id)
            if not doc:
                return
            await session.execute(
                delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
            )
            for chunk, vec in zip(geo_chunks, vectors, strict=True):
                session.add(
                    DocumentChunk(
                        document_id=document_id,
                        course_id=course_id,
                        page_number=chunk.page_number,
                        chunk_index=chunk.chunk_index,
                        section_title=chunk.section_title,
                        content=chunk.content,
                        bboxes=chunk.bboxes,
                        embedding=vec,
                    )
                )
            doc.page_count = extracted.page_count
            doc.chunk_count = len(geo_chunks)
            doc.empty_pages = list(extracted.empty_pages)
            doc.image_only_pages = list(extracted.image_only_pages)
            doc.sections = list(extracted.sections)
            doc.status = "ready"
            doc.error_message = None
            await session.commit()

        await _emit_progress(job_id, status="completed", progress_pct=100, stage="Document ready")
    except Exception as exc:
        logger.exception("Document ingestion failed for %s", document_id)
        async with factory() as session:
            doc = await session.get(Document, document_id)
            if doc:
                doc.status = "failed"
                doc.error_message = str(exc)[:1500]
                await session.commit()
        await _emit_progress(
            job_id, status="failed", progress_pct=100, stage="Ingestion failed", error=str(exc)
        )
