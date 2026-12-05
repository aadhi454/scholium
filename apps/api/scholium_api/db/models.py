"""Normalized relational + vector SQLAlchemy models for Scholium."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from scholium_api.db.base import Base, PortableVector, TimestampMixin, UUIDPrimaryKeyMixin


class User(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(150), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    default_role: Mapped[str] = mapped_column(String(20), nullable=False, default="student")

    memberships: Mapped[list[CourseMembership]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class Course(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "courses"

    title: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    invite_code: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    owner_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )

    memberships: Mapped[list[CourseMembership]] = relationship(
        back_populates="course", cascade="all, delete-orphan"
    )
    documents: Mapped[list[Document]] = relationship(
        back_populates="course", cascade="all, delete-orphan"
    )
    study_packs: Mapped[list[StudyPack]] = relationship(
        back_populates="course", cascade="all, delete-orphan"
    )


class CourseMembership(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "course_memberships"
    __table_args__ = (UniqueConstraint("course_id", "user_id", name="uq_course_member"),)

    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(
        String(20), nullable=False, default="student"
    )  # instructor | ta | student

    course: Mapped[Course] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class Document(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("course_id", "sha256", name="uq_course_doc_sha256"),)

    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module_name: Mapped[str] = mapped_column(String(150), nullable=False, default="General")
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    s3_key: Mapped[str] = mapped_column(String(512), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    page_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    empty_pages: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    image_only_pages: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    sections: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", index=True
    )  # queued | processing | ready | failed
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    course: Mapped[Course] = relationship(back_populates="documents")
    chunks: Mapped[list[DocumentChunk]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        order_by="DocumentChunk.chunk_index",
    )


class DocumentChunk(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "document_chunks"
    __table_args__ = (Index("ix_chunks_doc_page", "document_id", "page_number"),)

    document_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    page_number: Mapped[int] = mapped_column(Integer, nullable=False)
    chunk_index: Mapped[int] = mapped_column(Integer, nullable=False)
    section_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # List of normalized [x0, y0, x1, y1] bounding rects in [0.0, 1.0] page coordinates
    bboxes: Mapped[list[list[float]]] = mapped_column(JSON, nullable=False, default=list)
    embedding: Mapped[list[float] | None] = mapped_column(PortableVector(768), nullable=True)

    document: Mapped[Document] = relationship(back_populates="chunks")


class StudyPack(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "study_packs"

    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    module_name: Mapped[str] = mapped_column(String(150), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    topic_query: Mapped[str] = mapped_column(String(500), nullable=False)
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False, default="Medium")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="generating", index=True
    )  # generating | insufficient_evidence | draft | published | archived | failed
    insufficient_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    source_document_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(36), nullable=True)

    course: Mapped[Course] = relationship(back_populates="study_packs")
    sections: Mapped[list[PackSection]] = relationship(
        back_populates="pack", cascade="all, delete-orphan", order_by="PackSection.position"
    )
    questions: Mapped[list[QuizQuestion]] = relationship(
        back_populates="pack", cascade="all, delete-orphan", order_by="QuizQuestion.position"
    )
    conflicts: Mapped[list[ConflictReport]] = relationship(
        back_populates="pack", cascade="all, delete-orphan"
    )
    attempts: Mapped[list[QuizAttempt]] = relationship(
        back_populates="pack", cascade="all, delete-orphan"
    )


class PackSection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "pack_sections"

    pack_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("study_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    block_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="concept"
    )  # summary | objective | concept | definition
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body_md: Mapped[str] = mapped_column(Text, nullable=False)
    cited_chunk_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    verification_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending"
    )  # verified | weak | unsupported | edited_by_human | pending
    verification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    pack: Mapped[StudyPack] = relationship(back_populates="sections")


class QuizQuestion(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "quiz_questions"

    pack_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("study_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    question_type: Mapped[str] = mapped_column(
        String(20), nullable=False, default="mcq"
    )  # mcq | short_answer
    difficulty: Mapped[str] = mapped_column(String(20), nullable=False, default="Medium")
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # List of {"id": "A", "text": "..."} for MCQ, empty for short_answer
    options: Mapped[list[dict[str, str]]] = mapped_column(JSON, nullable=False, default=list)
    correct_answer: Mapped[str] = mapped_column(Text, nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cited_chunk_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    verification_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending"
    )  # verified | weak | unsupported | edited_by_human | pending
    verification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    distractor_flags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    is_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    pack: Mapped[StudyPack] = relationship(back_populates="questions")


class ConflictReport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """Cross-source contradiction detected during synthesis/verification."""

    __tablename__ = "conflict_reports"

    pack_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("study_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    topic: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    chunk_a_id: Mapped[str] = mapped_column(String(36), nullable=False)
    chunk_b_id: Mapped[str] = mapped_column(String(36), nullable=False)
    resolution_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unresolved"
    )  # unresolved | resolved_a | resolved_b | clarified
    instructor_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    pack: Mapped[StudyPack] = relationship(back_populates="conflicts")


class QuizAttempt(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "quiz_attempts"

    pack_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("study_packs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="in_progress"
    )  # in_progress | submitted
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    max_score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    pack: Mapped[StudyPack] = relationship(back_populates="attempts")
    answers: Mapped[list[QuizAttemptAnswer]] = relationship(
        back_populates="attempt", cascade="all, delete-orphan"
    )


class QuizAttemptAnswer(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "quiz_attempt_answers"
    __table_args__ = (UniqueConstraint("attempt_id", "question_id", name="uq_attempt_question"),)

    attempt_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("quiz_attempts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    question_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("quiz_questions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    response_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    is_correct: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    points_awarded: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)

    attempt: Mapped[QuizAttempt] = relationship(back_populates="answers")


class GenerationJob(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "generation_jobs"

    course_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("courses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pack_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    document_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    job_type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # ingest_pdf | generate_pack | regenerate_item
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", index=True
    )  # queued | running | completed | failed
    progress_pct: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    current_stage: Mapped[str] = mapped_column(String(120), nullable=False, default="Queued")
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
