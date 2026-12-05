"""End-to-end API integration tests covering auth, corpus, generation, verification, studio, quiz, and analytics."""

from __future__ import annotations

import asyncio

from httpx import AsyncClient

from tests.conftest import make_test_pdf


async def _wait_for_job(client: AsyncClient, job_id: str, headers: dict[str, str]) -> dict:
    for _ in range(50):
        resp = await client.get(f"/v1/jobs/{job_id}", headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in {"completed", "failed"}:
            return data
        await asyncio.sleep(0.05)
    raise AssertionError(f"Job {job_id} did not finish in time")


async def test_full_scholium_lifecycle(api_client: AsyncClient) -> None:
    # 1. Register instructor and student
    inst_reg = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "prof@scholium.edu",
            "full_name": "Prof. Ada Lovelace",
            "password": "securepassword123",
            "default_role": "instructor",
        },
    )
    assert inst_reg.status_code == 201
    inst_token = inst_reg.json()["access_token"]
    inst_headers = {"Authorization": f"Bearer {inst_token}"}

    stud_reg = await api_client.post(
        "/v1/auth/register",
        json={
            "email": "student@scholium.edu",
            "full_name": "Alan Turing",
            "password": "securepassword123",
            "default_role": "student",
        },
    )
    assert stud_reg.status_code == 201
    stud_token = stud_reg.json()["access_token"]
    stud_headers = {"Authorization": f"Bearer {stud_token}"}

    # 2. Instructor creates course, student joins via invite code
    course_resp = await api_client.post(
        "/v1/courses",
        headers=inst_headers,
        json={"title": "Operating Systems", "code": "CS301", "description": "Kernel & memory"},
    )
    assert course_resp.status_code == 201
    course = course_resp.json()
    course_id = course["id"]
    invite_code = course["invite_code"]

    join_resp = await api_client.post(
        "/v1/courses/join",
        headers=stud_headers,
        json={"invite_code": invite_code},
    )
    assert join_resp.status_code == 200
    assert join_resp.json()["role"] == "student"

    # 3. Student cannot upload PDF (RBAC check)
    pdf_bytes = make_test_pdf(
        [
            (
                "2.1 Virtual Memory Paging",
                "Virtual memory allows processes to address more memory than physically installed RAM. "
                "The Memory Management Unit translates virtual addresses into physical frame addresses using a page table. "
                "A Translation Lookaside Buffer caches recent virtual-to-physical page translations.",
            ),
            (
                "2.2 Page Replacement",
                "When physical frames are full, the operating system selects a victim page using LRU or Clock algorithms. "
                "Dirty pages are written back to disk before eviction.",
            ),
        ]
    )
    forbidden_up = await api_client.post(
        f"/v1/courses/{course_id}/documents",
        headers=stud_headers,
        files={"file": ("vm.pdf", pdf_bytes, "application/pdf")},
    )
    assert forbidden_up.status_code == 403

    # 4. Instructor uploads PDF -> async ingestion -> ready + signed URL works
    up_resp = await api_client.post(
        f"/v1/courses/{course_id}/documents",
        headers=inst_headers,
        data={"module_name": "Memory Management"},
        files={"file": ("vm.pdf", pdf_bytes, "application/pdf")},
    )
    assert up_resp.status_code == 202
    doc_id = up_resp.json()["document"]["id"]
    job = await _wait_for_job(api_client, up_resp.json()["job_id"], inst_headers)
    assert job["status"] == "completed"

    docs_list = await api_client.get(f"/v1/courses/{course_id}/documents", headers=inst_headers)
    assert docs_list.status_code == 200
    assert docs_list.json()[0]["status"] == "ready"
    assert docs_list.json()[0]["chunk_count"] >= 2

    view_resp = await api_client.get(f"/v1/documents/{doc_id}/view-url", headers=inst_headers)
    assert view_resp.status_code == 200
    signed_path = view_resp.json()["url"].replace("http://localhost:8000", "")
    pdf_dl = await api_client.get(signed_path)
    assert pdf_dl.status_code == 200
    assert pdf_dl.content.startswith(b"%PDF-")

    # 5. Insufficient evidence gate blocks hallucination
    insuff_resp = await api_client.post(
        f"/v1/courses/{course_id}/packs/generate",
        headers=inst_headers,
        json={
            "module_name": "Astro",
            "topic_query": "quantum chromodynamics quark gluon plasma",
            "difficulty": "Hard",
            "mcq_count": 2,
            "short_answer_count": 1,
        },
    )
    assert insuff_resp.status_code == 202
    await _wait_for_job(api_client, insuff_resp.json()["job_id"], inst_headers)
    insuff_pack = await api_client.get(
        f"/v1/packs/{insuff_resp.json()['pack_id']}", headers=inst_headers
    )
    assert insuff_pack.status_code == 200
    assert insuff_pack.json()["status"] == "insufficient_evidence"

    # 6. Full study pack generation + parallel verification + studio editing
    gen_resp = await api_client.post(
        f"/v1/courses/{course_id}/packs/generate",
        headers=inst_headers,
        json={
            "module_name": "Memory Management",
            "topic_query": "Virtual Memory Paging and Translation Lookaside Buffer",
            "difficulty": "Medium",
            "mcq_count": 2,
            "short_answer_count": 1,
            "document_ids": [doc_id],
        },
    )
    assert gen_resp.status_code == 202
    pack_id = gen_resp.json()["pack_id"]
    gen_job = await _wait_for_job(api_client, gen_resp.json()["job_id"], inst_headers)
    assert gen_job["status"] == "completed"

    # Student cannot inspect unpublished draft
    assert (await api_client.get(f"/v1/packs/{pack_id}", headers=stud_headers)).status_code == 403
    assert (
        await api_client.get(f"/v1/packs/{pack_id}/learn", headers=stud_headers)
    ).status_code == 403

    pack_detail = (await api_client.get(f"/v1/packs/{pack_id}", headers=inst_headers)).json()
    assert pack_detail["status"] == "draft"
    assert len(pack_detail["sections"]) >= 3
    assert len(pack_detail["questions"]) == 3
    assert pack_detail["evidence_chunks"], "Studio must resolve chunk bboxes for PDF highlighting"
    for q in pack_detail["questions"]:
        assert q["verification_status"] in {"verified", "weak", "unsupported"}

    # Surgical edit + single-question regeneration
    first_q = pack_detail["questions"][0]
    regen_resp = await api_client.post(
        f"/v1/packs/{pack_id}/questions/{first_q['id']}/regenerate",
        headers=inst_headers,
        json={"instruction": "Focus on TLB lookup"},
    )
    assert regen_resp.status_code == 200
    assert "Revised" in regen_resp.json()["prompt"]

    # 7. Publish study pack
    pub_resp = await api_client.post(f"/v1/packs/{pack_id}/publish", headers=inst_headers)
    assert pub_resp.status_code == 200
    assert pub_resp.json()["status"] == "published"

    # 8. Student learns and takes quiz (answer keys hidden until submit!)
    learn_resp = await api_client.get(f"/v1/packs/{pack_id}/learn", headers=stud_headers)
    assert learn_resp.status_code == 200
    learn_data = learn_resp.json()
    for q in learn_data["questions"]:
        assert "correct_answer" not in q
        assert "explanation" not in q

    att_resp = await api_client.post(f"/v1/packs/{pack_id}/attempts", headers=stud_headers)
    assert att_resp.status_code == 200
    attempt_id = att_resp.json()["attempt_id"]

    # Submit answers (answer Q1 correctly with "A", Q2 incorrectly with "D")
    mcq_qs = [q for q in learn_data["questions"] if q["question_type"] == "mcq"]
    answers_payload = {mcq_qs[0]["id"]: "A", mcq_qs[1]["id"]: "D"}
    save_resp = await api_client.put(
        f"/v1/attempts/{attempt_id}/answers",
        headers=stud_headers,
        json={"answers": answers_payload},
    )
    assert save_resp.status_code == 200

    submit_resp = await api_client.post(f"/v1/attempts/{attempt_id}/submit", headers=stud_headers)
    assert submit_resp.status_code == 200
    graded = submit_resp.json()
    assert graded["status"] == "submitted"
    assert graded["score"] == 1.0
    assert graded["max_score"] == 2.0
    assert graded["results"][0]["explanation"]

    # 9. Instructor views Concept-Gap Analytics
    ana_resp = await api_client.get(f"/v1/packs/{pack_id}/analytics", headers=inst_headers)
    assert ana_resp.status_code == 200
    ana = ana_resp.json()
    assert ana["total_submitted_attempts"] == 1
    assert ana["average_mcq_score_pct"] == 50.0
    assert len(ana["concept_gaps"]) >= 1
    assert ana["concept_gaps"][0]["document_name"] == "vm.pdf"
