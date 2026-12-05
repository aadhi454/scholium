PY := .venv/bin/python

.PHONY: help install-api install-web api worker web test lint format docker-up docker-down

help:
	@echo "Scholium development commands:"
	@echo "  make api         Run FastAPI backend on :8000"
	@echo "  make worker      Run ARQ worker (when QUEUE_BACKEND=redis)"
	@echo "  make web         Run Next.js frontend on :3000"
	@echo "  make test        Run backend & worker pytest suite"
	@echo "  make lint        Run ruff and frontend typecheck"
	@echo "  make docker-up   Launch full Postgres+pgvector, Redis, MinIO, API, Worker, Web stack"

api:
	$(PY) -m uvicorn scholium_api.main:app --reload --host 127.0.0.1 --port 8000

worker:
	$(PY) -m arq scholium_worker.main.WorkerSettings

web:
	cd apps/web && npm run dev

test:
	$(PY) -m pytest -q

lint:
	.venv/bin/ruff check apps tests
	cd apps/web && npm run typecheck

format:
	.venv/bin/ruff format apps tests

docker-up:
	docker compose -f infra/docker-compose.yml up --build -d

docker-down:
	docker compose -f infra/docker-compose.yml down
