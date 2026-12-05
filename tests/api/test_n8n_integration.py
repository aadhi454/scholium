"""Tests for n8n signed outbound webhooks, inbound PDF ingestion, and mastery digest endpoints."""

from __future__ import annotations

import asyncio
import base64
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from scholium_api.adapters.n8n import sign_webhook_payload
from scholium_api.config import reset_settings_cache
from tests.conftest import make_test_pdf


def _start_webhook_listener() -> tuple[ThreadingHTTPServer, list[dict[str, Any]], str]:
    captured: list[dict[str, Any]] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            captured.append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "raw": raw,
                    "json": json.loads(raw.decode("utf-8")),
                }
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/webhook/scholium-events"
    return server, captured, url


async def _register_user(client: AsyncClient, email: str, role: str) -> str:
    resp = await client.post(
        "/v1/auth/register",
        json={
            "email": email,
            "full_name": f"Test {role.title()}",
            "password": "password123",
            "default_role": role,
        },
    )
    assert resp.status_code == 201
    return resp.json()["access_token"]


async def _wait_job(client: AsyncClient, job_id: str, headers: dict[str, str]) -> dict[str, Any]:
    for _ in range(50):
        resp = await client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in {"completed", "failed"}:
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish")


async def test_n8n_outbound_webhook_hmac_and_inbound_endpoints(
    api_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    server, captured, webhook_url = _start_webhook_listener()
    try:
        webhook_secret = "n8n-hmac-test-secret"
        ingest_token = "n8n-inbound-token-xyz"
        monkeypatch.setenv("N8N_WEBHOOK_URL", webhook_url)
        monkeypatch.setenv("N8N_WEBHOOK_SECRET", webhook_secret)
        monkeypatch.setenv("N8N_INGEST_TOKEN", ingest_token)
        monkeypatch.setenv("MASTERY_ALERT_THRESHOLD_PCT", "70.0")
        reset_settings_cache()

        inst_token = await _register_user(api_client, "prof_n8n@scholium.edu", "instructor")
        inst_hdr = {"Authorization": f"Bearer {inst_token}"}

        # 1. Check status endpoint never leaks secret values
        st_resp = await api_client.get("/v1/integrations/n8n/status", headers=inst_hdr)
        assert st_resp.status_code == 200
        assert st_resp.json() == {
            "webhook_configured": True,
            "webhook_hmac_signing": True,
            "inbound_token_configured": True,
            "mastery_alert_threshold_pct": 70.0,
        }

        # 2. Ping webhook & validate HMAC signature header
        ping_resp = await api_client.post(
            "/v1/integrations/n8n/test-webhook",
            headers=inst_hdr,
            json={"note": "Check signature"},
        )
        assert ping_resp.status_code == 200
        assert ping_resp.json()["delivered"] is True
        assert len(captured) == 1
        req_rec = captured[0]
        assert req_rec["json"]["event"] == "scholium.ping"
        expected_sig = sign_webhook_payload(req_rec["raw"], webhook_secret)
        assert req_rec["headers"]["x-scholium-signature"] == expected_sig

        # 3. Create course & test inbound n8n PDF ingestion security + flow
        course_resp = await api_client.post(
            "/v1/courses",
            headers=inst_hdr,
            json={"title": "Automated Course", "code": "CS450", "description": "n8n sync"},
        )
        assert course_resp.status_code == 201
        course_id = course_resp.json()["id"]
        invite_code = course_resp.json()["invite_code"]

        pdf_bytes = make_test_pdf(
            [
                (
                    "1.1 Write-Ahead Logging",
                    "Write-ahead logging records every mutation on disk before dirty database pages flush.",
                )
            ]
        )
        bad_auth = await api_client.post(
            "/v1/integrations/n8n/ingest-pdf",
            headers={"X-Scholium-Automation-Token": "wrong-token"},
            json={
                "course_id": course_id,
                "module_name": "Sync",
                "filename": "wal.pdf",
                "pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
            },
        )
        assert bad_auth.status_code == 401

        good_ingest = await api_client.post(
            "/v1/integrations/n8n/ingest-pdf",
            headers={"X-Scholium-Automation-Token": ingest_token},
            json={
                "course_id": course_id,
                "module_name": "Sync",
                "filename": "wal.pdf",
                "pdf_base64": base64.b64encode(pdf_bytes).decode("ascii"),
            },
        )
        assert good_ingest.status_code == 202
        doc_id = good_ingest.json()["document"]["id"]
        ingest_job = await _wait_job(api_client, good_ingest.json()["job_id"], inst_hdr)
        assert ingest_job["status"] == "completed"

        # Generate pack -> publish -> verify study_pack.published webhook
        gen_resp = await api_client.post(
            f"/v1/courses/{course_id}/packs/generate",
            headers=inst_hdr,
            json={
                "module_name": "Sync",
                "topic_query": "write-ahead logging disk dirty pages",
                "difficulty": "Medium",
                "mcq_count": 2,
                "short_answer_count": 0,
                "document_ids": [doc_id],
            },
        )
        assert gen_resp.status_code == 202
        pack_id = gen_resp.json()["pack_id"]
        gen_job = await _wait_job(api_client, gen_resp.json()["job_id"], inst_hdr)
        assert gen_job["status"] == "completed"

        pub_resp = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=inst_hdr)
        assert pub_resp.status_code == 200
        assert any(evt["json"]["event"] == "study_pack.published" for evt in captured)

        # Student joins & submits wrong answer -> emits quiz.submitted & shows in mastery-digest
        stu_token = await _register_user(api_client, "stu_n8n@scholium.edu", "student")
        stu_hdr = {"Authorization": f"Bearer {stu_token}"}
        await api_client.post(
            "/v1/courses/join", headers=stu_hdr, json={"invite_code": invite_code}
        )

        learn_resp = await api_client.get(f"/v1/packs/{pack_id}/learn", headers=stu_hdr)
        questions = learn_resp.json()["questions"]
        att_resp = await api_client.post(f"/v1/packs/{pack_id}/attempts", headers=stu_hdr)
        att_id = att_resp.json()["attempt_id"]
        await api_client.put(
            f"/v1/attempts/{att_id}/answers",
            headers=stu_hdr,
            json={"answers": [{"question_id": q["id"], "response_text": "Z"} for q in questions]},
        )
        sub_resp = await api_client.post(f"/v1/attempts/{att_id}/submit", headers=stu_hdr)
        assert sub_resp.status_code == 200

        quiz_events = [evt for evt in captured if evt["json"]["event"] == "quiz.submitted"]
        assert len(quiz_events) == 1
        assert quiz_events[0]["json"]["data"]["below_threshold"] is True
        assert quiz_events[0]["json"]["data"]["score_pct"] == 0.0

        digest_resp = await api_client.get(
            f"/v1/integrations/n8n/courses/{course_id}/mastery-digest",
            headers={"X-Scholium-Automation-Token": ingest_token},
        )
        assert digest_resp.status_code == 200
        digest_data = digest_resp.json()
        assert digest_data["submitted_attempts_count"] == 1
        assert len(digest_data["flagged_gaps"]) >= 1
        assert digest_data["flagged_gaps"][0]["document_name"] == "wal.pdf"
    finally:
        server.shutdown()
        server.server_close()


def test_n8n_workflow_blueprints_are_valid_json() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    wf_dir = repo_root / "infra" / "n8n" / "workflows"
    files = sorted(wf_dir.glob("*.json"))
    assert len(files) == 3
    for wf_file in files:
        parsed = json.loads(wf_file.read_text(encoding="utf-8"))
        assert isinstance(parsed["nodes"], list) and len(parsed["nodes"]) >= 3
        assert isinstance(parsed["connections"], dict)
