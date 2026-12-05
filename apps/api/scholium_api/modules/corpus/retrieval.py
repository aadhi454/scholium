"""Hybrid Retrieval Engine: pgvector + tsvector RRF on Postgres; NumPy + BM25 RRF on SQLite."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from scholium_api.adapters.llm import AIProvider
from scholium_api.config import Settings, get_settings
from scholium_api.db.models import Document, DocumentChunk


@dataclass(frozen=True)
class RetrievedChunk:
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


@dataclass(frozen=True)
class HybridRetrievalResult:
    query: str
    sufficient_evidence: bool
    reason: str
    chunks: list[RetrievedChunk]


_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")


def _tokenize(text_val: str) -> list[str]:
    return _TOKEN_RE.findall((text_val or "").lower())


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    va = np.asarray(a, dtype=np.float32)
    vb = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
    if denom <= 1e-9:
        return 0.0
    return float(np.dot(va, vb) / denom)


async def hybrid_retrieve(
    db: AsyncSession,
    *,
    ai_provider: AIProvider,
    course_id: str,
    query: str,
    document_ids: list[str] | None = None,
    top_k: int | None = None,
    min_score: float | None = None,
    settings: Settings | None = None,
) -> HybridRetrievalResult:
    """Retrieve relevant chunks using hybrid dense + lexical ranking with strict evidence gating."""
    cfg = settings or get_settings()
    eff_top_k = top_k or cfg.retrieval_top_k
    eff_min_score = cfg.retrieval_min_score if min_score is None else min_score
    clean_query = query.strip()
    if not clean_query:
        return HybridRetrievalResult(
            query=query, sufficient_evidence=False, reason="Query is empty.", chunks=[]
        )

    query_vec = await ai_provider.embed_query(clean_query)

    if cfg.is_postgres:
        # Native pgvector + PostgreSQL ts_rank_cd hybrid RRF
        doc_filter = "AND dc.document_id = ANY(:doc_ids)" if document_ids else ""
        sql = text(
            f"""
            WITH vec AS (
                SELECT dc.id, 1 - (dc.embedding <=> CAST(:qvec AS vector)) AS vscore,
                       ROW_NUMBER() OVER (ORDER BY dc.embedding <=> CAST(:qvec AS vector)) AS vrank
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                WHERE dc.course_id = :cid AND d.status = 'ready' {doc_filter}
                ORDER BY dc.embedding <=> CAST(:qvec AS vector)
                LIMIT :pool
            ),
            lex AS (
                SELECT dc.id,
                       ts_rank_cd(to_tsvector('english', dc.content), plainto_tsquery('english', :qtext)) AS lscore,
                       ROW_NUMBER() OVER (
                           ORDER BY ts_rank_cd(to_tsvector('english', dc.content), plainto_tsquery('english', :qtext)) DESC
                       ) AS lrank
                FROM document_chunks dc
                JOIN documents d ON d.id = dc.document_id
                WHERE dc.course_id = :cid AND d.status = 'ready' {doc_filter}
                  AND to_tsvector('english', dc.content) @@ plainto_tsquery('english', :qtext)
                LIMIT :pool
            )
            SELECT dc.id, dc.document_id, d.filename, dc.page_number, dc.section_title,
                   dc.content, dc.bboxes,
                   COALESCE(vec.vscore, 0.0) AS vector_score,
                   COALESCE(lex.lscore, 0.0) AS lexical_score,
                   (COALESCE(1.0 / (60 + vec.vrank), 0.0) + COALESCE(1.0 / (60 + lex.lrank), 0.0)) AS rrf_score
            FROM document_chunks dc
            JOIN documents d ON d.id = dc.document_id
            LEFT JOIN vec ON vec.id = dc.id
            LEFT JOIN lex ON lex.id = dc.id
            WHERE (vec.id IS NOT NULL OR lex.id IS NOT NULL)
            ORDER BY rrf_score DESC, vector_score DESC
            LIMIT :top_k
            """
        )
        params: dict[str, object] = {
            "qvec": str(query_vec),
            "qtext": clean_query,
            "cid": course_id,
            "pool": max(20, eff_top_k * 3),
            "top_k": eff_top_k,
        }
        if document_ids:
            params["doc_ids"] = document_ids
        rows = (await db.execute(sql, params)).all()
        candidates = [
            RetrievedChunk(
                chunk_id=r.id,
                document_id=r.document_id,
                document_name=r.filename,
                page_number=r.page_number,
                section_title=r.section_title,
                content=r.content,
                bboxes=r.bboxes or [],
                vector_score=float(r.vector_score),
                lexical_score=float(r.lexical_score),
                combined_score=float(r.vector_score),
            )
            for r in rows
        ]
    else:
        # SQLite / in-memory hybrid: dense cosine + BM25 lexical + RRF
        stmt = (
            select(DocumentChunk, Document.filename)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.course_id == course_id, Document.status == "ready")
        )
        if document_ids:
            stmt = stmt.where(DocumentChunk.document_id.in_(document_ids))
        rows = (await db.execute(stmt)).all()
        if not rows:
            return HybridRetrievalResult(
                query=clean_query,
                sufficient_evidence=False,
                reason="No indexed ready documents exist in this course.",
                chunks=[],
            )

        q_tokens = _tokenize(clean_query)
        doc_tokens_list = [_tokenize(chunk.content) for chunk, _ in rows]
        n_docs = len(rows)
        avg_dl = sum(len(t) for t in doc_tokens_list) / max(1, n_docs)
        df: dict[str, int] = {}
        for toks in doc_tokens_list:
            for tok in set(toks):
                df[tok] = df.get(tok, 0) + 1

        scored: list[tuple[float, float, float, DocumentChunk, str]] = []
        for (chunk, fname), d_toks in zip(rows, doc_tokens_list, strict=True):
            vscore = _cosine(query_vec, chunk.embedding or [])
            # BM25 lexical score
            tf_map: dict[str, int] = {}
            for tok in d_toks:
                tf_map[tok] = tf_map.get(tok, 0) + 1
            dl = len(d_toks) or 1
            bm25 = 0.0
            for qt in q_tokens:
                tf = tf_map.get(qt, 0)
                if tf == 0:
                    continue
                idf = math.log(1.0 + (n_docs - df.get(qt, 0) + 0.5) / (df.get(qt, 0) + 0.5))
                bm25 += idf * (tf * 2.2) / (tf + 1.2 * (0.25 + 0.75 * dl / max(1.0, avg_dl)))
            scored.append((vscore, bm25, 0.0, chunk, fname))

        by_vec = sorted(scored, key=lambda x: x[0], reverse=True)
        vec_rank = {item[3].id: idx + 1 for idx, item in enumerate(by_vec)}
        by_lex = sorted([s for s in scored if s[1] > 0], key=lambda x: x[1], reverse=True)
        lex_rank = {item[3].id: idx + 1 for idx, item in enumerate(by_lex)}

        rrf_items: list[tuple[float, RetrievedChunk]] = []
        for vscore, lscore, _, chunk, fname in scored:
            rrf = 1.0 / (60 + vec_rank[chunk.id])
            if chunk.id in lex_rank:
                rrf += 1.0 / (60 + lex_rank[chunk.id])
            # Blend cosine and normalized lexical signal for cutoff check
            lex_bonus = min(0.35, lscore * 0.08)
            effective_score = max(vscore, min(1.0, vscore * 0.75 + lex_bonus))
            rrf_items.append(
                (
                    rrf,
                    RetrievedChunk(
                        chunk_id=chunk.id,
                        document_id=chunk.document_id,
                        document_name=fname,
                        page_number=chunk.page_number,
                        section_title=chunk.section_title,
                        content=chunk.content,
                        bboxes=chunk.bboxes or [],
                        vector_score=round(vscore, 4),
                        lexical_score=round(lscore, 4),
                        combined_score=round(effective_score, 4),
                    ),
                )
            )
        rrf_items.sort(key=lambda pair: (pair[0], pair[1].combined_score), reverse=True)
        candidates = [c for _, c in rrf_items[:eff_top_k]]

    filtered = [c for c in candidates if c.combined_score >= eff_min_score]
    if not filtered:
        best = max((c.combined_score for c in candidates), default=0.0)
        return HybridRetrievalResult(
            query=clean_query,
            sufficient_evidence=False,
            reason=(
                f"No passages met relevance threshold ({eff_min_score:.2f}; best={best:.3f}). "
                "Upload relevant readings or broaden your topic query."
            ),
            chunks=[],
        )

    return HybridRetrievalResult(
        query=clean_query,
        sufficient_evidence=True,
        reason=f"Retrieved {len(filtered)} grounded passage(s).",
        chunks=filtered,
    )
