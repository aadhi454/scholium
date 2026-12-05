# Scholium Architecture

## System Overview

1. **Unified Relational + Vector Persistence:** `PostgreSQL 16 + pgvector` stores courses, memberships, documents, page-bound chunks with normalized bounding-box rects (`bboxes`), embeddings (`vector(768)`), study pack sections, quiz questions, conflicts, and graded student attempts in a single ACID store. For zero-infrastructure local development/testing, `DATABASE_URL=sqlite+aiosqlite:///...` activates an equivalent NumPy cosine + BM25 RRF hybrid search fallback.
2. **Asynchronous Ingestion & Generation:** PDF parsing, embedding, synthesis, and parallel verification execute in background workers (`ARQ + Redis` in production, `asyncio` background tasks locally), streaming real-time stage updates to the Next.js UI over **Server-Sent Events (SSE)**.
3. **Click-to-Page Evidence Proof:** Every `DocumentChunk` retains normalized `[x0, y0, x1, y1]` line bounding boxes extracted by PyMuPDF. Clicking any citation pill in the Evidence Studio jumps the `PDF.js` canvas to the target page and renders translucent amber overlays over the exact cited lines.
4. **Parallel Verification & Conflict Radar:** Every generated note section and every quiz question is verified concurrently (`asyncio.gather`) for source entailment and MCQ distractor quality, and multi-passage conflicts block publishing (`409 Conflict`) until resolved by an instructor.
