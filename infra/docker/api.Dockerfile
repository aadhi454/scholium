FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY apps/api ./apps/api
COPY apps/worker ./apps/worker
RUN pip install --upgrade pip && pip install ./apps/api ./apps/worker

RUN useradd --create-home --uid 1000 scholium && chown -R scholium:scholium /app
USER scholium

EXPOSE 8000
CMD ["uvicorn", "scholium_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
