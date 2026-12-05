"""Initial Scholium schema with PostgreSQL pgvector HNSW and GIN tsvector indexes."""

from __future__ import annotations

from sqlalchemy import text

import scholium_api.db.models  # noqa: F401
from alembic import op
from scholium_api.db.base import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        bind.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(bind=bind)
    if bind.dialect.name == "postgresql":
        bind.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_chunks_embedding_hnsw "
                "ON document_chunks USING hnsw (embedding vector_cosine_ops)"
            )
        )
        bind.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_chunks_content_tsv "
                "ON document_chunks USING gin (to_tsvector('english', content))"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    Base.metadata.drop_all(bind=bind)
