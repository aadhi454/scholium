"""Isolated test fixtures for Scholium API and Worker tests."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pymupdf
import pytest
from asgi_lifespan import LifespanManager
from httpx import ASGITransport, AsyncClient

from scholium_api.config import reset_settings_cache
from scholium_api.db.session import reset_db_state
from scholium_api.main import create_app


def make_test_pdf(pages: list[tuple[str, str]], *, encrypt: bool = False) -> bytes:
    """Create a real multi-page PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    for heading, body in pages:
        page = doc.new_page(width=595, height=842)
        if heading:
            page.insert_text((50, 70), heading, fontsize=16, fontname="helv")
        if body:
            page.insert_textbox(
                pymupdf.Rect(50, 110, 540, 780),
                body,
                fontsize=11,
                fontname="helv",
            )
    if encrypt:
        buf = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner123",
            user_pw="user123",
        )
    else:
        buf = doc.tobytes()
    doc.close()
    return buf


@pytest.fixture
async def api_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    db_file = tmp_path / "test_scholium.db"
    storage_dir = tmp_path / "objects"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("QUEUE_BACKEND", "inprocess")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(storage_dir))
    monkeypatch.setenv("LLM_PROVIDER", "local_extractive")
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.15")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-scholium-pytest-only-12345")

    reset_settings_cache()
    await reset_db_state()

    app = create_app()
    async with LifespanManager(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client

    await reset_db_state()
    reset_settings_cache()
