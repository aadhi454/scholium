# Scholium Deployment Guide

## 1. Local Zero-Infrastructure Development
Requires Python 3.12+ (`uv`) and Node.js 18.18+ (`npm`):
```bash
cp infra/env/.env.example .env
# Populate GOOGLE_API_KEY (or OPENAI_API_KEY), or use LLM_PROVIDER=local_extractive for offline tests.
.venv/bin/python -m uvicorn scholium_api.main:app --host 127.0.0.1 --port 8000
cd apps/web && npm run dev
```

## 2. Containerized Production Topology (`infra/docker-compose.yml`)
Services:
- `postgres`: `pgvector/pgvector:pg16` with HNSW vector + GIN `tsvector` indexes
- `redis`: `redis:7-alpine` for ARQ job queues and SSE Pub/Sub
- `minio`: S3-compatible private PDF storage
- `api`: FastAPI (`apps/api`)
- `worker`: ARQ async worker (`apps/worker`)
- `web`: Next.js standalone production server (`apps/web`)

Run database migrations against PostgreSQL:
```bash
cd apps/api
DATABASE_URL=postgresql+asyncpg://scholium:scholium@localhost:5432/scholium ../../.venv/bin/alembic upgrade head
```

Bring up the full stack:
```bash
export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
export GOOGLE_API_KEY="<your-key>"
docker compose -f infra/docker-compose.yml up --build -d
```
