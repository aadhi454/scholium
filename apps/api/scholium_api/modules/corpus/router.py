"""Corpus management: PDF upload, pre-signed viewing, deletion, and hybrid evidence search."""

from __future__ import annotations

import hashlib
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Response,
    UploadFile,
    status,
)
from pydantic import BaseModel, Field
from sqlalchemy import select

from scholium_api.adapters.llm import AIConfigurationError, get_ai_provider
from scholium_api.adapters.queue import enqueue_ingest_pdf
from scholium_api.adapters.storage import LocalStorageAdapter, get_storage_adapter
from scholium_api.auth.deps import (
    CurrentUser,
    DbSession,
    get_course_membership,
    require_course_instructor,
)
from scholium_api.config import get_settings
from scholium_api.db.base import new_uuid
from scholium_api.db.models import CourseMembership, Document, GenerationJob
from scholium_api.modules.corpus.retrieval import hybrid_retrieve

router = APIRouter(tags=["corpus"])


class DocumentItemResponse(BaseModel):
    id: str
    course_id: str
    module_name: str
    filename: str
    file_size_bytes: int
    page_count: int
    chunk_count: int
    empty_pages: list[int]
    image_only_pages: list[int]
    sections: list[str]
    status: str
    error_message: str | None = None
    created_at: datetime


class DocumentUploadAccepted(BaseModel):
    document: DocumentItemResponse
    job_id: str | None = None
    duplicate: bool = False
    message: str


class ViewUrlResponse(BaseModel):
    document_id: str
    filename: str
    url: str
    expires_in_seconds: int


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    document_ids: list[str] | None = None
    top_k: int = Field(default=6, ge=1, le=20)
    min_score: float | None = Field(default=None, ge=0.0, le=1.0)


class SearchChunkResponse(BaseModel):
    chunk_id: str
    document_id: str
    document_name: str
    page_number: int
    section_title: str | None
    content: str
    bboxes: list[list[float]]
    vector_score: float
    lexical_score: float
    combined_score: float


class SearchResponse(BaseModel):
    query: str
    sufficient_evidence: bool
    reason: str
    chunks: list[SearchChunkResponse]


def _doc_response(doc: Document) -> DocumentItemResponse:
    return DocumentItemResponse(
        id=doc.id,
        course_id=doc.course_id,
        module_name=doc.module_name,
        filename=doc.filename,
        file_size_bytes=doc.file_size_bytes,
        page_count=doc.page_count,
        chunk_count=doc.chunk_count,
        empty_pages=list(doc.empty_pages or []),
        image_only_pages=list(doc.image_only_pages or []),
        sections=list(doc.sections or []),
        status=doc.status,
        error_message=doc.error_message,
        created_at=doc.created_at,
    )


async def validate_and_queue_pdf(
    *,
    course_id: str,
    filename: str,
    data: bytes,
    module_name: str,
    db: DbSession,
) -> tuple[DocumentUploadAccepted, int]:
    """Validate PDF bytes, deduplicate SHA-256, store object, and queue geometry ingestion."""
    settings = get_settings()
    if not settings.ai_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"AI provider '{settings.llm_provider}' credentials are not configured on the server.",
        )

    safe_name = Path((filename or "upload.pdf").replace("\\", "/")).name
    if Path(safe_name).suffix.lower() != ".pdf":
        raise HTTPException(status_code=400, detail="Only .pdf files are supported.")
    if not data:
        raise HTTPException(status_code=400, detail="Uploaded PDF file is empty.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"PDF exceeds {settings.max_upload_mb} MB limit."
        )
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(status_code=400, detail="File is missing a valid %PDF- header.")

    sha256 = hashlib.sha256(data).hexdigest()
    existing = await db.scalar(
        select(Document).where(Document.course_id == course_id, Document.sha256 == sha256)
    )
    if existing is not None and existing.status in {"ready", "queued", "processing"}:
        return (
            DocumentUploadAccepted(
                document=_doc_response(existing),
                duplicate=True,
                message="Identical PDF already exists in this course; existing index reused.",
            ),
            status.HTTP_200_OK,
        )

    doc_id = new_uuid()
    s3_key = f"courses/{course_id}/documents/{doc_id}.pdf"
    storage = get_storage_adapter(settings)
    await storage.put_bytes(s3_key, data, content_type="application/pdf")

    if existing is not None and existing.status == "failed":
        await db.delete(existing)
        await db.flush()

    doc = Document(
        id=doc_id,
        course_id=course_id,
        module_name=module_name.strip() or "General",
        filename=safe_name,
        s3_key=s3_key,
        sha256=sha256,
        file_size_bytes=len(data),
        status="queued",
    )
    job = GenerationJob(
        id=new_uuid(),
        course_id=course_id,
        document_id=doc_id,
        job_type="ingest_pdf",
        status="queued",
        progress_pct=5,
        current_stage="Queued for PDF geometry extraction",
    )
    db.add(doc)
    db.add(job)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        await storage.delete_object(s3_key)
        raise
    await db.refresh(doc)

    await enqueue_ingest_pdf(doc_id, job.id)
    return (
        DocumentUploadAccepted(
            document=_doc_response(doc),
            job_id=job.id,
            duplicate=False,
            message="PDF uploaded and queued for geometry parsing & hybrid indexing.",
        ),
        status.HTTP_202_ACCEPTED,
    )


@router.post(
    "/v1/courses/{course_id}/documents",
    response_model=DocumentUploadAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_document(
    course_id: str,
    response: Response,
    file: Annotated[UploadFile, File(...)],
    db: DbSession,
    _member: Annotated[CourseMembership, Depends(require_course_instructor)],
    module_name: Annotated[str, Form(max_length=150)] = "General",
) -> DocumentUploadAccepted:
    data = await file.read()
    accepted, http_status = await validate_and_queue_pdf(
        course_id=course_id,
        filename=file.filename or "upload.pdf",
        data=data,
        module_name=module_name,
        db=db,
    )
    response.status_code = http_status
    return accepted


@router.get("/v1/courses/{course_id}/documents", response_model=list[DocumentItemResponse])
async def list_documents(
    course_id: str, user: CurrentUser, db: DbSession
) -> list[DocumentItemResponse]:
    await get_course_membership(course_id, user, db)
    rows = (
        await db.scalars(
            select(Document)
            .where(Document.course_id == course_id)
            .order_by(Document.created_at.desc())
        )
    ).all()
    return [_doc_response(d) for d in rows]


@router.get("/v1/documents/{document_id}/view-url", response_model=ViewUrlResponse)
async def get_document_view_url(
    document_id: str, user: CurrentUser, db: DbSession
) -> ViewUrlResponse:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    await get_course_membership(doc.course_id, user, db)
    storage = get_storage_adapter()
    url = await storage.generate_presigned_get_url(doc.s3_key, expires_seconds=600)
    return ViewUrlResponse(
        document_id=doc.id,
        filename=doc.filename,
        url=url,
        expires_in_seconds=600,
    )


@router.delete("/v1/documents/{document_id}")
async def delete_document(document_id: str, user: CurrentUser, db: DbSession) -> dict[str, object]:
    doc = await db.get(Document, document_id)
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found.")
    membership = await get_course_membership(doc.course_id, user, db)
    if membership.role not in {"instructor", "ta"}:
        raise HTTPException(status_code=403, detail="Instructor role required.")
    s3_key = doc.s3_key
    await db.delete(doc)
    await db.commit()
    await get_storage_adapter().delete_object(s3_key)
    return {"deleted": True, "document_id": document_id}


@router.post("/v1/courses/{course_id}/search", response_model=SearchResponse)
async def search_course_corpus(
    course_id: str,
    payload: SearchRequest,
    user: CurrentUser,
    db: DbSession,
) -> SearchResponse:
    await get_course_membership(course_id, user, db)
    settings = get_settings()
    try:
        ai_provider = get_ai_provider(settings)
    except AIConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    res = await hybrid_retrieve(
        db,
        ai_provider=ai_provider,
        course_id=course_id,
        query=payload.query,
        document_ids=payload.document_ids,
        top_k=payload.top_k,
        min_score=payload.min_score,
        settings=settings,
    )
    return SearchResponse(
        query=res.query,
        sufficient_evidence=res.sufficient_evidence,
        reason=res.reason,
        chunks=[
            SearchChunkResponse(
                chunk_id=c.chunk_id,
                document_id=c.document_id,
                document_name=c.document_name,
                page_number=c.page_number,
                section_title=c.section_title,
                content=c.content,
                bboxes=c.bboxes,
                vector_score=c.vector_score,
                lexical_score=c.lexical_score,
                combined_score=c.combined_score,
            )
            for c in res.chunks
        ],
    )


@router.get("/v1/storage/objects/{key:path}")
async def serve_signed_local_object(
    key: str,
    exp: Annotated[int, Query(...)],
    sig: Annotated[str, Query(...)],
) -> Response:
    """Serves HMAC-signed private PDFs when STORAGE_BACKEND=local."""
    settings = get_settings()
    storage = get_storage_adapter(settings)
    if not isinstance(storage, LocalStorageAdapter):
        raise HTTPException(status_code=404, detail="Local object endpoint inactive in S3 mode.")
    if not storage.verify_signature(key, exp, sig):
        raise HTTPException(status_code=403, detail="Expired or invalid storage signature.")
    try:
        content = await storage.get_bytes(key)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Object not found.") from exc
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Cache-Control": "private, max-age=300"},
    )
