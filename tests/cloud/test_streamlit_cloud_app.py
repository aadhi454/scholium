"""Tests for Streamlit Community Cloud adapter, Neon/Supabase URL normalization, and UI flows."""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from scholium_api.config import reset_settings_cache
from scholium_api.db.session import prepare_engine_url_and_args, reset_db_state
from scholium_cloud.runtime import (
    probe_database_connectivity,
    render_pdf_page_png,
    reset_db_connections,
    run_async,
    svc_generate_study_pack,
    svc_upload_and_ingest_pdf,
)
from tests.conftest import make_test_pdf


def test_neon_supabase_ssl_url_normalization() -> None:
    clean_url, args = prepare_engine_url_and_args(
        "postgresql+asyncpg://user:pass@ep-cool.neon.tech/scholium?sslmode=require&channel_binding=require"
    )
    assert "sslmode" not in clean_url
    assert "channel_binding" not in clean_url
    assert args == {"ssl": "require"}

    pooler_url, pooler_args = prepare_engine_url_and_args(
        "postgres://postgres.proj:secret@aws-0-us-east-1.pooler.supabase.com:6543/postgres?sslmode=require&pgbouncer=true"
    )
    assert pooler_url.startswith("postgresql+asyncpg://")
    assert "pgbouncer" not in pooler_url
    assert pooler_args == {"ssl": "require", "statement_cache_size": 0}


def test_unresolvable_db_url_renders_gracefully_without_leaking_secrets(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+asyncpg://supersecretuser:supersecretpw@nonexistent.invalid.local:5432/scholium?sslmode=require",
    )
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ACCESS_KEY", "test-access")
    monkeypatch.setenv("S3_SECRET_KEY", "test-secret")
    monkeypatch.setenv("LLM_PROVIDER", "local_extractive")
    monkeypatch.setenv("JWT_SECRET_KEY", "production-test-secret-0000000000000000000000")

    reset_db_connections()
    probe = probe_database_connectivity()
    assert probe["ok"] is False
    assert "supersecretpw" not in (probe["reason"] or "")
    assert "supersecretuser" not in (probe["reason"] or "")

    repo_root = Path(__file__).resolve().parents[2]
    at = AppTest.from_file(str(repo_root / "streamlit_app.py"), default_timeout=20)
    at.run()
    assert not at.exception
    assert len(at.error) >= 1
    assert "supersecretpw" not in at.error[0].value

    run_async(reset_db_state())
    reset_settings_cache()


def test_pymupdf_bbox_png_rendering() -> None:
    pdf = make_test_pdf([("1.1 Paging", "Memory frames map virtual pages to physical RAM.")])
    png_bytes = render_pdf_page_png(pdf, 1, ((0.08, 0.12, 0.85, 0.22),), dpi=100)
    assert png_bytes.startswith(b"\x89PNG")
    assert len(png_bytes) > 1000


def test_streamlit_app_ui_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "st_test.db"
    obj_dir = tmp_path / "st_objects"

    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_path}")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(obj_dir))
    monkeypatch.setenv("LLM_PROVIDER", "local_extractive")
    monkeypatch.setenv("RETRIEVAL_MIN_SCORE", "0.15")
    monkeypatch.setenv("ALLOW_EPHEMERAL_LOCAL", "true")
    monkeypatch.setenv("JWT_SECRET_KEY", "streamlit-test-secret-0000000000000000000000")

    reset_settings_cache()
    run_async(reset_db_state())
    reset_db_connections()

    repo_root = Path(__file__).resolve().parents[2]
    at = AppTest.from_file(str(repo_root / "streamlit_app.py"), default_timeout=20)
    at.run()
    assert not at.exception

    # Register instructor via Streamlit form
    at.text_input(key="reg_name").set_value("Prof. Ada")
    at.text_input(key="reg_email").set_value("ada_st@scholium.edu")
    at.text_input(key="reg_pw").set_value("securepass123")
    reg_btn = next(b for b in at.button if "Create Workspace Account" in b.label)
    reg_btn.click()
    at.run()
    assert not at.exception
    assert at.session_state["user"]["email"] == "ada_st@scholium.edu"

    # Create course via form
    at.text_input(key="cc_code").set_value("CS310")
    at.text_input(key="cc_title").set_value("Distributed Systems")
    create_btn = next(b for b in at.button if "Create Course" in b.label)
    create_btn.click()
    at.run()
    assert not at.exception
    course = at.session_state["active_course"]
    assert course["code"] == "CS310"

    # Ingest PDF & generate study pack via domain services, then open Studio UI
    pdf = make_test_pdf(
        [
            (
                "1.1 Consensus",
                "Consensus protocols ensure distributed replicas agree on a single state machine log despite crash faults.",
            )
        ]
    )
    run_async(
        svc_upload_and_ingest_pdf(
            course_id=course["id"],
            filename="consensus.pdf",
            raw_bytes=pdf,
            module_name="Consensus",
        )
    )
    gen = run_async(
        svc_generate_study_pack(
            course_id=course["id"],
            module_name="Consensus",
            topic_query="Consensus protocols distributed replicas log",
            difficulty="Medium",
            mcq_count=2,
            short_answer_count=1,
            document_ids=[],
        )
    )
    assert gen["status"] == "draft"

    at.session_state["active_pack_id"] = gen["pack_id"]
    at.session_state["view"] = "studio"
    at.run()
    assert not at.exception
    # Verify Evidence Studio renders section titles and highlighted PDF image without error
    assert len(at.get("image")) >= 1

    # Publish from Studio
    publish_btn = next(b for b in at.button if "Publish" in b.label)
    publish_btn.click()
    at.run()
    assert not at.exception

    run_async(reset_db_state())
    reset_settings_cache()
