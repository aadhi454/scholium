<div align="center">

# Scholium

### *Source-Grounded Curriculum & Evidence Studio*

**Every concept proven. Every question anchored.**

[![Live App](https://img.shields.io/badge/Streamlit_Cloud-Live_Demo-FF4B4B?style=for-the-badge&logo=streamlit&logoColor=white)](https://scholium-studio.streamlit.app/)
[![n8n Workflows](https://img.shields.io/badge/n8n-Workflow_Automation-EA4B71?style=for-the-badge&logo=n8n&logoColor=white)](#n8n-workflow-automation)
[![License: MIT](https://img.shields.io/badge/License-MIT-3730A3?style=for-the-badge)](LICENSE)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=for-the-badge&logo=python&logoColor=white)](.python-version)
[![FastAPI](https://img.shields.io/badge/API-FastAPI_Async-009688?style=for-the-badge&logo=fastapi&logoColor=white)](apps/api)
[![Next.js 14](https://img.shields.io/badge/Web-Next.js_14-111827?style=for-the-badge&logo=nextdotjs&logoColor=white)](apps/web)

[Live Studio](https://scholium-studio.streamlit.app/) • [Features](#core-capabilities) • [Architecture](#system-architecture) • [n8n Automation](#n8n-workflow-automation) • [Quick Start](#quick-start) • [Cloud Deploy](#streamlit-community-cloud) • [License](#license)

</div>

---

## Why Scholium?

Most AI study generators act as black boxes: they summarize text without page provenance, invent plausible-sounding distractors, and quietly hide contradictions between lecture slides and textbook editions.

**Scholium** treats every generated study section and quiz item as an auditable claim anchored to exact normalized PDF geometry `[x0, y0, x1, y1]`:

| Capability | Typical AI Quiz Generators | Scholium |
| :--- | :--- | :--- |
| **Source Provenance** | Unlinked summaries or vague page guesses | Normalized PDF bounding-box highlights per claim & question |
| **Hallucination Control** | Single-pass LLM generation | Parallel claim/question auditor (`Verified` / `Weak` / `Unsupported`) |
| **Distractor Quality** | Easily guessable options | Automated distractor linter & single-click item regeneration |
| **Multi-PDF Conflicts** | Silent blending of conflicting facts | Contradiction Radar blocks cohort publish until resolved |
| **Student Analytics** | Overall percentage only | Concept-gap accuracy mapped back to textbook pages & sections |

---

## Core Capabilities

<details open>
<summary><b>1. Split-Screen Evidence Studio & Click-to-Page Proof</b></summary>

- Side-by-side workspace pairing structured study sections (`summary`, `key_concept`, `comparison`, `definition`) and assessment items against the source PDF.
- Clicking any citation pill renders the exact textbook page with highlighted bounding boxes—via `pdfjs-dist` canvas overlays in Next.js (`apps/web`) or high-DPI PyMuPDF overlays in Streamlit (`streamlit_app.py`).
- Inline instructor editing promotes verified revisions to `edited_by_human` with full version tracking across `v1`, `v2+` republishes.

</details>

<details>
<summary><b>2. Geometry-Aware Ingestion & Hybrid RRF Retrieval</b></summary>

- Extracts layout blocks, section headings, page boundaries, and normalized coordinates `[x0, y0, x1, y1]` using PyMuPDF (`fitz`).
- Hybrid retrieval combines semantic vector similarity + lexical keyword search via **Reciprocal Rank Fusion (RRF)**:
  - **PostgreSQL + `pgvector`**: HNSW cosine index + GIN `tsvector` FTS.
  - **Zero-Infra SQLite Mode**: NumPy cosine similarity + BM25 lexical scoring.

</details>

<details>
<summary><b>3. Parallel Verification, Distractor Linting & Contradiction Radar</b></summary>

- **Verification Badges**: Audits every generated note block and question answer key in parallel (`verified`, `weak`, `unsupported`, `edited_by_human`).
- **Distractor Linter**: Flags weak multiple-choice options (e.g., *"all of the above"*, length outliers, verbatim clue leakage) before students see them.
- **Contradiction Radar**: Compares claims across uploaded course PDFs and blocks publishing until instructors record a source-of-truth resolution.

</details>

<details>
<summary><b>4. Closed-Loop Student Focus Player & Concept-Gap Mastery</b></summary>

- Strips answer keys and explanations cleanly from pre-submission quiz payloads so answers cannot be inspected client-side.
- Grades submissions server-side, stores structured attempt diagnostics, supports retakes, and aggregates per-page / per-section mastery lowest-first for instructors.

</details>

<details>
<summary><b>5. Bidirectional n8n Workflow Orchestration</b></summary>

- Dispatches `HMAC-SHA256` signed webhooks (`X-Scholium-Signature`) on `study_pack.published`, `quiz.submitted` (`below_threshold` alerts with cited weak question chunks), and `scholium.ping`.
- Exposes token-protected inbound endpoints (`X-Scholium-Automation-Token`) for automated external PDF ingestion and weekly concept-gap mastery digests, paired with 3 importable n8n workflow blueprints.

</details>

---

## System Architecture

```mermaid
flowchart LR
    PDF["Course PDFs"] --> ING["PyMuPDF Geometry Extractor<br/>& Page-Bounded Chunker"]
    ING --> DB[("PostgreSQL + pgvector<br/>or SQLite Zero-Infra")]
    ING --> OBJ[("S3 / R2 Object Store<br/>or Local HMAC Store")]
    DB --> RRF["Hybrid Retrieval<br/>(Vector + FTS RRF)"]
    RRF --> SYN["Structured Study Pack<br/>& Quiz Synthesizer"]
    SYN --> VER["Parallel Verifier,<br/>Distractor Linter &<br/>Contradiction Radar"]
    VER --> STU["Split-Screen Evidence Studio<br/>(Next.js or Streamlit Cloud)"]
    STU --> PUB["Published Pack (v1+)"]
    PUB --> QZ["Student Focus Quiz<br/>& Concept-Gap Analytics"]
    PUB -.->|"study_pack.published (HMAC)"| N8N["n8n Workflows<br/>Alerts · PDF Sync · Weekly Digest"]
    QZ -.->|"quiz.submitted (below_threshold)"| N8N
    N8N -.->|"POST /v1/integrations/n8n/ingest-pdf"| ING
```

### Dual Deployment Topology
1. **Standalone Web + API Stack (`apps/web` + `apps/api` + `apps/worker`):** Async FastAPI backend with Argon2/JWT authentication, course-scoped RBAC, SSE job progress streaming, ARQ/Redis or in-process workers, and Next.js 14 App Router UI.
2. **Streamlit Community Cloud App (`streamlit_app.py` + `scholium_cloud/`):** Single-process adapter reusing Scholium's async SQLAlchemy domain services, hybrid retrieval, and PyMuPDF bbox renderer via `st.secrets` and a persistent background asyncio loop.

---

## Quick Start

Choose the workflow that fits your environment:

<details open>
<summary><b>Option A — Run the Streamlit Studio Locally</b></summary>

```bash
# 1. Create and activate a Python 3.12 virtual environment
python3.12 -m venv .venv
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Configure local secrets (optional: set LLM_PROVIDER=local_extractive for offline mode)
cp .streamlit/secrets.toml.example .streamlit/secrets.toml

# 4. Launch Streamlit
streamlit run streamlit_app.py
```

</details>

<details>
<summary><b>Option B — Full Next.js + FastAPI Stack (Zero-Infra Mode)</b></summary>

```bash
# 1. Copy environment template
cp infra/env/.env.example .env
# Add GOOGLE_API_KEY (or set LLM_PROVIDER=local_extractive for deterministic offline testing)

# 2. Start FastAPI backend (:8000)
.venv/bin/python -m uvicorn scholium_api.main:app --reload --host 127.0.0.1 --port 8000

# 3. Start Next.js frontend (:3000) in a second terminal
cd apps/web && npm install && npm run dev
```

Or use the included [`Makefile`](Makefile) shortcuts: `make api`, `make web`, `make worker`, `make test`, `make lint`.

</details>

<details>
<summary><b>Option C — Docker Compose Production Stack (Postgres + pgvector, Redis, MinIO, n8n)</b></summary>

```bash
export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export N8N_INGEST_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export GOOGLE_API_KEY="your-gemini-api-key"
docker compose -f infra/docker-compose.yml up --build -d
```

- Web UI: `http://localhost:3000` · FastAPI Docs: `http://localhost:8000/docs` · n8n Canvas: `http://localhost:5678`

</details>

---

## Streamlit Community Cloud

The repository is pre-configured for **Streamlit Community Cloud**:

| File | Role |
| :--- | :--- |
| [`streamlit_app.py`](streamlit_app.py) | Main Streamlit UI (Auth, Courses, Hub, Evidence Studio, Quiz, Analytics) |
| [`scholium_cloud/runtime.py`](scholium_cloud/runtime.py) | `st.secrets` bridge, async event-loop bridge, DNS/placeholder diagnostics, domain services |
| [`requirements.txt`](requirements.txt) | Cloud-compatible Python dependency list |
| [`.python-version`](.python-version) | Pinned runtime (`3.12`) |
| [`.streamlit/config.toml`](.streamlit/config.toml) | Editorial Warm Paper theme, XSRF protection, 50 MB upload cap |
| [`.streamlit/secrets.toml.example`](.streamlit/secrets.toml.example) | Ready-to-copy Secrets template |

<details>
<summary><b>Production Secrets Reference (App Settings → Secrets)</b></summary>

For permanent cloud persistence across container restarts, configure a managed **Neon** or **Supabase** PostgreSQL (`pgvector`) database and **Cloudflare R2** / **Supabase S3** bucket:

- `DATABASE_URL` — `postgresql://` or `postgresql+asyncpg://` URL (auto-normalized for `asyncpg`, SSL, and Supabase PgBouncer poolers)
- `STORAGE_BACKEND = "s3"` with `S3_ENDPOINT_URL`, `S3_BUCKET`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_REGION`
- `JWT_SECRET_KEY` — Strong random string (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`)
- `LLM_PROVIDER` (`gemini`, `openai`, or `local_extractive`) and `GOOGLE_API_KEY` / `OPENAI_API_KEY`
- *(Optional)* `N8N_WEBHOOK_URL`, `N8N_WEBHOOK_SECRET`, `N8N_INGEST_TOKEN` for connecting external n8n workflows

</details>

---

## n8n Workflow Automation

Scholium supports bidirectional **n8n** orchestration via signed webhooks and automated course endpoints (see [`infra/n8n/README.md`](infra/n8n/README.md)):

- **Outbound Events (HMAC-SHA256 signed via `X-Scholium-Signature`):**
  - `study_pack.published` when an instructor publishes or republishes a study pack
  - `quiz.submitted` with `score_pct`, `below_threshold`, and cited weak question chunks
  - `scholium.ping` triggered from **Course Hub → n8n Workflow Automation & Webhooks** (supports `Session n8n Webhook URL Override` for instant n8n Cloud / tunnel testing) or `POST /v1/integrations/n8n/test-webhook`
- **Inbound & Scheduled Endpoints (`X-Scholium-Automation-Token`):**
  - `POST /v1/integrations/n8n/ingest-pdf` — push external PDFs (e.g., Google Drive / Gmail) into course indexing
  - `GET /v1/integrations/n8n/courses/{course_id}/mastery-digest` — fetch weekly page-grounded concept gaps
- **Importable Blueprints:** Ready-to-import workflows in [`infra/n8n/workflows/`](infra/n8n/workflows/) (`01_scholium_event_router.json`, `02_external_pdf_to_scholium.json`, `03_weekly_mastery_digest.json`) plus an `n8n` container (`:5678`) in [`infra/docker-compose.yml`](infra/docker-compose.yml).

---

## Repository Layout

```text
scholium/
├── apps/
│   ├── api/                 # Async FastAPI service, Alembic migrations, Auth/RBAC, RRF retrieval, S3/LLM adapters
│   ├── web/                 # Next.js 14 App Router Studio UI + pdfjs-dist bounding-box overlay viewer
│   └── worker/              # PyMuPDF geometry extraction, chunking, synthesis, parallel verifier & linter
├── scholium_cloud/          # Streamlit Cloud runtime bridge, secret bootstrap & service layer
├── streamlit_app.py         # Streamlit Community Cloud entrypoint
├── docs/                    # Architecture, security model, and deployment documentation
├── infra/                   # Dockerfiles, docker-compose.yml (incl. n8n), workflows/, .env.example
├── tests/                   # 15 pytest checks: API e2e, n8n webhooks, security/conflicts, Streamlit AppTest, worker PDF geometry
├── requirements.txt         # Streamlit Cloud root dependencies
├── Makefile                 # Local dev & verification shortcuts
└── LICENSE                  # MIT License
```

---

## Verification & Quality Checks

```bash
# Python lint, formatting & test suite (API, worker geometry, security, Streamlit Cloud AppTest)
.venv/bin/ruff format --check apps scholium_cloud streamlit_app.py tests
.venv/bin/ruff check apps scholium_cloud streamlit_app.py tests
.venv/bin/pytest -v

# Next.js TypeScript check & production build
cd apps/web && npm run typecheck && npm run build
```

See [`docs/architecture.md`](docs/architecture.md), [`docs/security_model.md`](docs/security_model.md), and [`docs/deployment.md`](docs/deployment.md) for detailed design and security notes.

---

## License

Distributed under the **MIT License**. See [`LICENSE`](LICENSE) for full terms.
