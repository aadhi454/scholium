"""Security, RBAC, signed storage, distractor lint, and Cross-Source Contradiction Radar tests."""

from __future__ import annotations

import asyncio

from httpx import AsyncClient

from scholium_worker.pipelines.synthesizer import SynthesizedOption, SynthesizedQuestion
from scholium_worker.pipelines.verifier import lint_mcq_distractors
from tests.conftest import make_test_pdf


def test_distractor_linter_flags_weak_patterns() -> None:
    q = SynthesizedQuestion(
        question_type="mcq",
        difficulty="Medium",
        prompt="Which statement is true?",
        options=[
            SynthesizedOption(
                id="A",
                text="This is a very long detailed answer explaining every single aspect of virtual memory tables and page replacement rules.",
            ),
            SynthesizedOption(id="B", text="Short"),
            SynthesizedOption(id="C", text="All of the above"),
            SynthesizedOption(id="D", text="Short"),
        ],
        correct_answer="A",
        explanation="Test",
        cited_chunk_ids=["c1"],
    )
    flags = lint_mcq_distractors(q)
    assert any("Duplicate" in f for f in flags)
    assert any("all/none" in f for f in flags)
    assert any("longer" in f for f in flags)


async def test_contradiction_radar_blocks_publish_until_resolved(api_client: AsyncClient) -> None:
    inst_reg = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "inst2@scholium.edu",
            "full_name": "Prof. Grace Hopper",
            "password": "securepassword123",
            "default_role": "instructor",
        },
    )
    headers = {"Authorization": f"Bearer {inst_reg.json()['access_token']}"}
    course = (
        await api_client.post(
            "/v1/courses",
            headers=headers,
            json={"title": "Networking", "code": "CS401", "description": "Protocols"},
        )
    ).json()
    cid = course["id"]

    pdf_a = make_test_pdf(
        [
            (
                "3.1 Transport Delivery",
                "Transport reliability always guarantees ordered packet delivery and must preserve sequence flow.",
            )
        ]
    )
    pdf_b = make_test_pdf(
        [
            (
                "3.1 Transport Delivery Errata",
                "Transport delivery does not preserve ordered packet delivery and cannot guarantee sequence flow.",
            )
        ]
    )

    for fname, blob in [("lecture_a.pdf", pdf_a), ("errata_b.pdf", pdf_b)]:
        up = await api_client.post(
            f"/v1/courses/{cid}/documents",
            headers=headers,
            data={"module_name": "Transport"},
            files={"file": (fname, blob, "application/pdf")},
        )
        assert up.status_code == 202
        jid = up.json()["job_id"]
        for _ in range(50):
            j = (await api_client.get(f"/v1/jobs/{jid}", headers=headers)).json()
            if j["status"] == "completed":
                break
            await asyncio.sleep(0.05)

    gen = await api_client.post(
        f"/v1/courses/{cid}/packs/generate",
        headers=headers,
        json={
            "module_name": "Transport",
            "topic_query": "Transport ordered packet delivery sequence flow",
            "difficulty": "Medium",
            "mcq_count": 2,
            "short_answer_count": 0,
        },
    )
    assert gen.status_code == 202
    pack_id = gen.json()["pack_id"]
    jid = gen.json()["job_id"]
    for _ in range(50):
        j = (await api_client.get(f"/v1/jobs/{jid}", headers=headers)).json()
        if j["status"] == "completed":
            break
        await asyncio.sleep(0.05)

    detail = (await api_client.get(f"/v1/packs/{pack_id}", headers=headers)).json()
    assert len(detail["conflicts"]) >= 1
    conflict_id = detail["conflicts"][0]["id"]

    # Publishing while unresolved conflict exists must return 409 Conflict
    blocked = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=headers)
    assert blocked.status_code == 409

    # Resolve conflict then publish succeeds
    res = await api_client.patch(
        f"/v1/packs/{pack_id}/conflicts/{conflict_id}",
        headers=headers,
        json={"resolution_status": "resolved_b", "instructor_note": "Errata supersedes lecture."},
    )
    assert res.status_code == 200
    assert res.json()["resolution_status"] == "resolved_b"

    pub = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=headers)
    assert pub.status_code == 200
    assert pub.json()["status"] == "published"


async def test_signed_url_rejects_tampering(api_client: AsyncClient) -> None:
    resp = await api_client.get("/v1/storage/objects/courses/123/doc.pdf?exp=9999999999&sig=bad")
    assert resp.status_code == 403


async def test_query_token_rejected_and_path_traversal_blocked(
    api_client: AsyncClient, tmp_path, monkeypatch
) -> None:
    reg = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "sec@scholium.edu",
            "full_name": "Sec Tester",
            "password": "securepassword123",
            "default_role": "instructor",
        },
    )
    tok = reg.json()["access_token"]
    # Query-string token must be rejected
    bad_me = await api_client.get(f"/v1/auth/me?token={tok}")
    assert bad_me.status_code == 401

    # Header bearer token works
    ok_me = await api_client.get("/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
    assert ok_me.status_code == 200

    # LocalStorageAdapter explicitly rejects '..' traversal
    import pytest

    from scholium_api.adapters.storage import LocalStorageAdapter
    from scholium_api.config import get_settings

    adapter = LocalStorageAdapter(get_settings())
    with pytest.raises(ValueError, match="Invalid storage key"):
        adapter._safe_path("../outside.pdf")


async def test_rate_limiter_blocks_excess_requests(monkeypatch) -> None:
    import pytest
    from fastapi import HTTPException
    from starlette.requests import Request

    from scholium_api.adapters.rate_limit import RateLimiter, reset_rate_limits
    from scholium_api.config import reset_settings_cache

    monkeypatch.setenv("APP_ENV", "development")
    reset_settings_cache()
    reset_rate_limits()

    limiter = RateLimiter(max_requests=2, window_seconds=60, scope="test_rl")
    scope = {"type": "http", "client": ("10.0.0.1", 12345), "headers": []}
    req = Request(scope)

    await limiter(req)
    await limiter(req)
    with pytest.raises(HTTPException) as exc_info:
        await limiter(req)
    assert exc_info.value.status_code == 429

    reset_rate_limits()
    reset_settings_cache()


async def test_mcq_validation_republish_version_sse_and_retake(api_client: AsyncClient) -> None:
    inst = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "inst3@scholium.edu",
            "full_name": "Prof. Euler",
            "password": "securepassword123",
            "default_role": "instructor",
        },
    )
    ih = {"Authorization": f"Bearer {inst.json()['access_token']}"}
    stud = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "stud3@scholium.edu",
            "full_name": "Student Gauss",
            "password": "securepassword123",
            "default_role": "student",
        },
    )
    sh = {"Authorization": f"Bearer {stud.json()['access_token']}"}

    course = (
        await api_client.post(
            "/v1/courses",
            headers=ih,
            json={"title": "Algorithms", "code": "CS202", "description": "Graphs"},
        )
    ).json()
    cid = course["id"]
    await api_client.post(
        "/v1/courses/join", headers=sh, json={"invite_code": course["invite_code"]}
    )

    pdf = make_test_pdf(
        [
            (
                "1.1 Breadth First Search",
                "Breadth First Search explores vertices in layers using a FIFO queue and finds shortest unweighted paths.",
            )
        ]
    )
    up = await api_client.post(
        f"/v1/courses/{cid}/documents",
        headers=ih,
        files={"file": ("bfs.pdf", pdf, "application/pdf")},
    )
    up_job_id = up.json()["job_id"]

    # Stream SSE for ingestion job
    async with api_client.stream("GET", f"/v1/jobs/{up_job_id}/events", headers=ih) as sse_resp:
        assert sse_resp.status_code == 200
        body = (await sse_resp.aread()).decode()
        assert "completed" in body

    gen = await api_client.post(
        f"/v1/courses/{cid}/packs/generate",
        headers=ih,
        json={
            "module_name": "Graphs",
            "topic_query": "Breadth First Search FIFO queue shortest paths",
            "difficulty": "Easy",
            "mcq_count": 1,
            "short_answer_count": 0,
        },
    )
    pack_id = gen.json()["pack_id"]
    gen_job_id = gen.json()["job_id"]

    async with api_client.stream("GET", f"/v1/jobs/{gen_job_id}/events", headers=ih) as sse_gen:
        assert sse_gen.status_code == 200
        gen_body = (await sse_gen.aread()).decode()
        assert "completed" in gen_body

    detail = (await api_client.get(f"/v1/packs/{pack_id}", headers=ih)).json()
    q_id = detail["questions"][0]["id"]

    # Invalid MCQ answer key 'Z' must return 422
    bad_edit = await api_client.patch(
        f"/v1/packs/{pack_id}/questions/{q_id}",
        headers=ih,
        json={"correct_answer": "Z"},
    )
    assert bad_edit.status_code == 422

    # Valid edit works
    good_edit = await api_client.patch(
        f"/v1/packs/{pack_id}/questions/{q_id}",
        headers=ih,
        json={
            "options": [
                {"id": "A", "text": "FIFO queue"},
                {"id": "B", "text": "LIFO stack"},
                {"id": "C", "text": "Priority heap only"},
                {"id": "D", "text": "Hash ring"},
            ],
            "correct_answer": "A",
        },
    )
    assert good_edit.status_code == 200

    # Publish v1 then republish -> v2
    pub1 = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=ih)
    assert pub1.json()["version"] == 1
    pub2 = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=ih)
    assert pub2.json()["version"] == 2

    # Student attempt, submit, restore latest, and force_new retake
    att1 = (await api_client.post(f"/v1/packs/{pack_id}/attempts", headers=sh)).json()["attempt_id"]
    await api_client.put(f"/v1/attempts/{att1}/answers", headers=sh, json={"answers": {q_id: "A"}})
    await api_client.post(f"/v1/attempts/{att1}/submit", headers=sh)

    latest = (await api_client.get(f"/v1/packs/{pack_id}/my-latest-attempt", headers=sh)).json()
    assert latest["status"] == "submitted"
    assert latest["score"] == 1.0

    att2 = (
        await api_client.post(f"/v1/packs/{pack_id}/attempts?force_new=true", headers=sh)
    ).json()
    assert att2["attempt_id"] != att1
    assert att2["status"] == "in_progress"
