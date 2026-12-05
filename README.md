# Scholium — Source-Grounded Curriculum & Evidence Studio

> **Every concept proven. Every question anchored.**

Scholium is an independent curriculum authoring, verification, and diagnostic assessment platform. Instructors upload course PDFs, synthesize structured study packs and quizzes grounded strictly in retrieved passages, verify every claim and question side-by-side against highlighted bounding boxes on the original PDF pages, resolve cross-source contradictions, publish to student cohorts, and inspect concept-level mastery mapped back to exact textbook pages.

---

## Core Architecture

- **Frontend (`apps/web`):** Next.js 14 (App Router, TypeScript, Tailwind CSS) + `pdfjs-dist` canvas renderer with normalized `[x0, y0, x1, y1]` bounding-box highlight overlays, Split-Screen Evidence Studio, Student Focus Quiz Player, and Concept-Gap Analytics.
- **API (`apps/api`):** Async FastAPI + Pydantic v2 + Argon2/JWT authentication + Course-scoped RBAC + Server-Sent Events (SSE) progress streaming.
- **Workers (`apps/worker`):** PyMuPDF geometry/bounding-box extractor, page-bounded chunker, hybrid search (`pgvector` + `tsvector` RRF on PostgreSQL; NumPy cosine + BM25 RRF on SQLite), structured synthesis, parallel claim/question verification, distractor linting, and cross-source contradiction detection.
- **Infrastructure (`infra/docker-compose.yml`):** PostgreSQL 16 (`pgvector`), Redis 7 (`arq` + Pub/Sub), and MinIO/S3 object storage—with zero-infra local adapters (`sqlite+aiosqlite`, in-process `asyncio`, HMAC-signed local object store) for rapid local dev and CI.

---

## Local Development (Zero-Infra Mode)

1. **Create environment file:**
   ```bash
   cp infra/env/.env.example .env
   # Set GOOGLE_API_KEY (or OPENAI_API_KEY) in .env.
   # For offline deterministic testing without an LLM key, set LLM_PROVIDER=local_extractive.
   ```

2. **Start FastAPI backend (`:8000`):**
   ```bash
   .venv/bin/python -m uvicorn scholium_api.main:app --reload --host 127.0.0.1 --port 8000
   ```

3. **Start Next.js frontend (`:3000`):**
   ```bash
   cd apps/web && npm run dev
   ```

4. **Run tests & lint:**
   ```bash
   .venv/bin/pytest -v
   .venv/bin/ruff check apps scholium_cloud streamlit_app.py tests
   cd apps/web && npm run typecheck && npm run build
   ```

---

## Streamlit Community Cloud Deployment

Scholium includes a Streamlit Community Cloud entrypoint (`streamlit_app.py` + `scholium_cloud/`) that reuses the async FastAPI/SQLAlchemy/PyMuPDF domain core without needing a separate frontend host.

- **Entrypoint:** `streamlit_app.py`
- **Python version:** `.python-version` (`3.12`)
- **Dependencies:** `requirements.txt`
- **Theme & server config:** `.streamlit/config.toml`
- **Secrets template:** `.streamlit/secrets.toml.example`

### Required `st.secrets` in Production
Configure these in **App settings -> Secrets** on Streamlit Community Cloud (do **not** commit `.streamlit/secrets.toml`):

- `DATABASE_URL` — Managed PostgreSQL with `pgvector` (Neon or Supabase)
- `STORAGE_BACKEND = "s3"`, plus `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET`, `S3_REGION` (Cloudflare R2, Supabase S3, or AWS S3)
- `JWT_SECRET_KEY` — Strong random secret (`secrets.token_urlsafe(48)`)
- `LLM_PROVIDER` (`gemini`, `openai`, or `local_extractive`) and `GOOGLE_API_KEY` / `OPENAI_API_KEY`

Run the Streamlit app locally:
```bash
.venv/bin/streamlit run streamlit_app.py
```

---

## Production / Full Stack (Docker Compose)

```bash
export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export GOOGLE_API_KEY="your-key"
docker compose -f infra/docker-compose.yml up --build -d
```

See [`docs/architecture.md`](docs/architecture.md) and [`docs/security_model.md`](docs/security_model.md) for detailed design and security controls.
