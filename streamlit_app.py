"""Scholium — Streamlit Community Cloud Entry Point.

Source-grounded curriculum studio, split-screen PDF bounding-box verifier,
cohort quiz player, and concept-gap analytics backed by persistent Postgres/pgvector & S3.
"""

from __future__ import annotations

import streamlit as st

from scholium_cloud.runtime import (
    bootstrap_secrets_into_env,
    ensure_schema_initialized,
    fetch_pdf_bytes_cached,
    get_n8n_integration_status,
    get_runtime_diagnostics,
    probe_database_connectivity,
    render_pdf_page_png,
    reset_db_connections,
    run_async,
    svc_create_course,
    svc_delete_document,
    svc_generate_study_pack,
    svc_get_analytics,
    svc_get_or_start_attempt,
    svc_get_pack_detail,
    svc_hybrid_search,
    svc_join_course,
    svc_list_courses,
    svc_list_documents,
    svc_list_packs,
    svc_login,
    svc_publish_pack,
    svc_regenerate_question,
    svc_register,
    svc_resolve_conflict,
    svc_submit_attempt,
    svc_trigger_n8n_ping,
    svc_update_question,
    svc_update_section,
    svc_upload_and_ingest_pdf,
)

st.set_page_config(
    page_title="Scholium — Source-Grounded Curriculum Studio",
    page_icon=":material/menu_book:",
    layout="wide",
    initial_sidebar_state="collapsed",
)

bootstrap_secrets_into_env()

st.markdown(
    """
    <style>
      .stApp { background-color: #FAFAF8; color: #111827; }
      .scholium-card {
        background: #FFFFFF;
        border: 1px solid #E5E7EB;
        border-radius: 10px;
        padding: 1rem 1.15rem;
        margin-bottom: 0.75rem;
      }
      .scholium-badge {
        display: inline-block;
        padding: 2px 9px;
        border-radius: 9999px;
        font-size: 0.72rem;
        font-weight: 600;
        border: 1px solid transparent;
      }
      .badge-verified { background: #ECFDF5; color: #047857; border-color: #A7F3D0; }
      .badge-weak { background: #FFFBEB; color: #B45309; border-color: #FDE68A; }
      .badge-unsupported { background: #FEF2F2; color: #B91C1C; border-color: #FECACA; }
      .badge-edited { background: #EEF2FF; color: #3730A3; border-color: #C7D2FE; }
      .scholium-sub { color: #4B5563; font-size: 0.9rem; }
      .scholium-mono { font-family: ui-monospace, monospace; font-size: 0.8rem; color: #6B7280; }
    </style>
    """,
    unsafe_allow_html=True,
)


def _init_session() -> None:
    defaults: dict[str, object] = {
        "user": None,
        "view": "courses",  # courses | hub | studio | learn | analytics
        "active_course": None,
        "active_pack_id": None,
        "pdf_target": None,  # {document_id, document_name, s3_key, page_number, section_title, bboxes}
        "quiz_answers": {},
        "quiz_idx": 0,
        "n8n_override_url": "",
        "n8n_last_receipt": None,
    }
    for k, v in defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v


_init_session()


def _badge_html(status: str) -> str:
    norm = (status or "").lower()
    if norm == "verified":
        return '<span class="scholium-badge badge-verified">Verified</span>'
    if norm == "weak":
        return '<span class="scholium-badge badge-weak">Weak Support</span>'
    if norm == "unsupported":
        return '<span class="scholium-badge badge-unsupported">Unsupported</span>'
    if norm == "edited_by_human":
        return '<span class="scholium-badge badge-edited">Instructor Edited</span>'
    return f'<span class="scholium-badge">{status}</span>'


def _render_cloud_diagnostics_banner() -> bool:
    """Warn or block cleanly if Streamlit Cloud secrets are missing, placeholders, or unreachable."""
    diag = get_runtime_diagnostics()
    if diag.get("config_error"):
        st.error(diag["config_error"])
        if st.button("Retry Connection", key="retry_cfg_btn"):
            reset_db_connections()
            st.rerun()
        return False

    missing: list[str] = []
    if diag["is_cloud"] and not diag["ephemeral_allowed"]:
        if not diag["postgres_persistent"]:
            missing.append("`DATABASE_URL` (live external PostgreSQL + pgvector)")
        if not diag["storage_persistent"]:
            missing.append("`STORAGE_BACKEND='s3'` + live S3/R2 credentials")
    if not diag["ai_configured"]:
        missing.append(f"`{diag['llm_provider'].upper()}` API key")

    if diag.get("placeholders_detected"):
        st.warning(
            "**Template Placeholders Detected in Secrets:** Replace `"
            + "`, `".join(diag["placeholders_detected"])
            + "` in Streamlit **Manage app → Settings → Secrets** with real credentials."
        )

    if missing:
        st.warning(
            "**Configuration Required for Cloud Persistence & AI:** Add "
            + ", ".join(missing)
            + " in Streamlit **Manage app → Settings → Secrets** (see `.streamlit/secrets.toml.example`)."
        )
        if diag["is_cloud"] and not diag["postgres_persistent"] and not diag["ephemeral_allowed"]:
            return False

    db_probe = probe_database_connectivity()
    if not db_probe["ok"]:
        st.error(f"**Database Connection Blocked:** {db_probe['reason']}")
        st.info(
            "After updating `DATABASE_URL` in **Manage app → Settings → Secrets**, click **Retry Connection** below."
        )
        if st.button("Retry Connection", key="retry_dns_btn", type="primary"):
            reset_db_connections()
            st.rerun()
        return False

    return True


def _render_header() -> None:
    user = st.session_state["user"]
    c_left, c_right = st.columns([4, 2])
    with c_left:
        st.markdown("### Scholium · *Source-Grounded Curriculum Studio*")
    with c_right:
        if user:
            u_col, btn_col = st.columns([2, 1])
            with u_col:
                st.caption(f"**{user['full_name']}** (`{user['default_role']}`)")
            with btn_col:
                if st.button("Sign out", key="nav_logout", use_container_width=True):
                    st.session_state["user"] = None
                    st.session_state["view"] = "courses"
                    st.session_state["active_course"] = None
                    st.session_state["active_pack_id"] = None
                    st.rerun()
    st.divider()


# ------------------------------------------------------------------ View 1: Auth
def _view_auth() -> None:
    col_pitch, col_form = st.columns([1.3, 1.0], gap="large")
    with col_pitch:
        st.markdown("## Every concept proven. Every question anchored.")
        st.markdown(
            '<p class="scholium-sub">Transform textbook PDFs into verified study packs and '
            "diagnostic assessments—with bounding-box proof on the original page, parallel "
            "claim auditing, cross-source conflict detection, and concept-gap analytics.</p>",
            unsafe_allow_html=True,
        )
        st.markdown(
            """
            - **Click-to-Page Evidence Proof:** Jump from any claim or question straight to highlighted PDF lines.
            - **Parallel Verification & Conflict Radar:** Every note block, answer key, and distractor is audited before release.
            - **Closed Mastery Loop:** Map student quiz accuracy back to exact textbook pages.
            """
        )

    with col_form, st.container(border=True):
        tab_in, tab_reg = st.tabs(["Sign in", "Create account"])
        with tab_in, st.form("login_form"):
            email = st.text_input("Email", placeholder="you@university.edu", key="login_email")
            password = st.text_input("Password", type="password", key="login_pw")
            submitted = st.form_submit_button(
                "Sign in to Scholium", type="primary", use_container_width=True
            )
            if submitted:
                try:
                    st.session_state["user"] = run_async(svc_login(email=email, password=password))
                    st.session_state["view"] = "courses"
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))

        with tab_reg, st.form("register_form"):
            full_name = st.text_input("Full Name", placeholder="Prof. Ada Lovelace", key="reg_name")
            reg_email = st.text_input("Email", placeholder="ada@university.edu", key="reg_email")
            reg_pw = st.text_input("Password (8+ chars)", type="password", key="reg_pw")
            role = st.selectbox("Account Role", ["instructor", "student"], key="reg_role")
            reg_sub = st.form_submit_button(
                "Create Workspace Account", type="primary", use_container_width=True
            )
            if reg_sub:
                if len(reg_pw) < 8:
                    st.error("Password must be at least 8 characters.")
                else:
                    try:
                        st.session_state["user"] = run_async(
                            svc_register(
                                email=reg_email,
                                full_name=full_name,
                                password=reg_pw,
                                default_role=role,
                            )
                        )
                        st.session_state["view"] = "courses"
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


# ------------------------------------------------------------------ View 2: Courses
def _view_courses() -> None:
    user = st.session_state["user"]
    st.markdown("## Your Courses")
    courses = run_async(svc_list_courses(user["id"]))

    col_list, col_side = st.columns([2, 1], gap="large")
    with col_list:
        if not courses:
            st.info("No courses yet. Create a course or join with an invite code on the right.")
        for c in courses:
            with st.container(border=True):
                c1, c2 = st.columns([3, 1])
                with c1:
                    st.markdown(f"**{c['code']} · {c['title']}** (`{c['role']}`)")
                    if c["description"]:
                        st.caption(c["description"])
                    if c["invite_code"]:
                        st.caption(f"Student Invite Code: `{c['invite_code']}`")
                with c2:
                    if st.button(
                        "Open Course", key=f"open_course_{c['id']}", use_container_width=True
                    ):
                        st.session_state["active_course"] = c
                        st.session_state["view"] = "hub"
                        st.rerun()

    with col_side:
        if user["default_role"] != "student":
            with st.container(border=True):
                st.markdown("**Create New Course**")
                with st.form("create_course_form"):
                    code = st.text_input("Course Code", placeholder="CS301", key="cc_code")
                    title = st.text_input("Title", placeholder="Operating Systems", key="cc_title")
                    desc = st.text_area("Description (optional)", height=70, key="cc_desc")
                    if st.form_submit_button(
                        "Create Course", type="primary", use_container_width=True
                    ):
                        try:
                            created = run_async(
                                svc_create_course(
                                    user_id=user["id"], title=title, code=code, description=desc
                                )
                            )
                            st.session_state["active_course"] = created
                            st.session_state["view"] = "hub"
                            st.rerun()
                        except Exception as exc:
                            st.error(str(exc))

        with st.container(border=True):
            st.markdown("**Join Course via Invite Code**")
            with st.form("join_course_form"):
                inv = st.text_input("Invite Code", placeholder="6–8 character code")
                if st.form_submit_button("Join Cohort", use_container_width=True):
                    try:
                        joined = run_async(svc_join_course(user_id=user["id"], invite_code=inv))
                        st.session_state["active_course"] = joined
                        st.session_state["view"] = "hub"
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))


# ------------------------------------------------------------------ View 3: Course Hub
def _view_hub() -> None:
    course = st.session_state["active_course"]
    if st.button("← Back to Courses", key="hub_back"):
        st.session_state["view"] = "courses"
        st.rerun()

    st.markdown(f"## {course['code']} · {course['title']}")
    if course.get("invite_code"):
        st.caption(f"Student Invite Code: `{course['invite_code']}`")

    is_instructor = course["role"] in {"instructor", "ta"}
    if not is_instructor:
        packs = run_async(svc_list_packs(course["id"], published_only=True))
        st.markdown("### Published Study Packs")
        if not packs:
            st.info("No published study packs in this course yet.")
            return
        for p in packs:
            with st.container(border=True):
                c1, c2 = st.columns([3, 1])
                c1.markdown(f"**{p['title']}**")
                c1.caption(f"{p['module_name']} · {p['difficulty']} · v{p['version']}")
                if c2.button(
                    "Study & Quiz", key=f"learn_{p['id']}", type="primary", use_container_width=True
                ):
                    st.session_state["active_pack_id"] = p["id"]
                    st.session_state["quiz_answers"] = {}
                    st.session_state["quiz_idx"] = 0
                    st.session_state["view"] = "learn"
                    st.rerun()
        return

    # Instructor Hub
    docs = run_async(svc_list_documents(course["id"]))
    packs = run_async(svc_list_packs(course["id"], published_only=False))

    col_corpus, col_packs = st.columns([1.0, 1.35], gap="large")
    with col_corpus:
        with st.container(border=True):
            st.markdown("**Upload Source PDF**")
            with st.form("upload_pdf_form", clear_on_submit=True):
                mod = st.text_input("Module Name", value="Module 1")
                pdf_file = st.file_uploader("Select Textbook PDF", type=["pdf"])
                if st.form_submit_button(
                    "Upload & Index Geometry", type="primary", use_container_width=True
                ):
                    if not pdf_file:
                        st.error("Please select a PDF file.")
                    else:
                        with st.spinner("Extracting bounding boxes, chunking & indexing..."):
                            try:
                                res = run_async(
                                    svc_upload_and_ingest_pdf(
                                        course_id=course["id"],
                                        filename=pdf_file.name,
                                        raw_bytes=pdf_file.getvalue(),
                                        module_name=mod,
                                    )
                                )
                                msg = (
                                    "Duplicate reused."
                                    if res["duplicate"]
                                    else f"Indexed {res['chunk_count']} chunks."
                                )
                                st.success(msg)
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))

        with st.container(border=True):
            st.markdown(f"**Course Corpus ({len(docs)})**")
            selected_doc_ids: list[str] = []
            if not docs:
                st.caption("No PDFs indexed yet.")
            for d in docs:
                c_chk, c_del = st.columns([4, 1])
                if c_chk.checkbox(
                    f"{d['filename']} ({d['page_count']}p, {d['chunk_count']} chunks)",
                    key=f"doc_sel_{d['id']}",
                ):
                    selected_doc_ids.append(d["id"])
                if c_del.button("Delete", key=f"del_doc_{d['id']}"):
                    run_async(svc_delete_document(d["id"]))
                    st.rerun()

        with st.container(border=True):
            st.markdown("**Live Hybrid Evidence Search**")
            q = st.text_input("Search query", placeholder="Test retrieval...", key="hub_search_q")
            if st.button("Search Corpus", key="hub_search_btn") and q.strip():
                try:
                    res = run_async(svc_hybrid_search(course_id=course["id"], query=q.strip()))
                    st.info(res["reason"])
                    for ch in res["chunks"][:4]:
                        st.caption(
                            f"**{ch['document_name']} p.{ch['page_number']}** (score {ch['combined_score']:.2f}): "
                            f"{ch['content'][:200]}..."
                        )
                except Exception as exc:
                    st.error(str(exc))

    with col_packs:
        with st.container(border=True):
            st.markdown("**Author New Verified Study Pack**")
            with st.form("gen_pack_form"):
                g1, g2 = st.columns(2)
                pack_mod = g1.text_input("Module", value="Module 1")
                difficulty = g2.selectbox("Difficulty", ["Easy", "Medium", "Hard"], index=1)
                topic = st.text_input(
                    "Topic / Chapter Focus", placeholder="e.g., Virtual Memory Paging"
                )
                c1, c2 = st.columns(2)
                mcq_n = int(c1.number_input("MCQs", min_value=1, max_value=20, value=4))
                sa_n = int(c2.number_input("Short Answer", min_value=0, max_value=10, value=2))
                if st.form_submit_button(
                    "Generate & Verify Study Pack",
                    type="primary",
                    disabled=len(docs) == 0,
                    use_container_width=True,
                ):
                    if not topic.strip():
                        st.error("Enter a topic focus.")
                    else:
                        with st.spinner(
                            "Running hybrid retrieval, synthesis & parallel verification..."
                        ):
                            try:
                                out = run_async(
                                    svc_generate_study_pack(
                                        course_id=course["id"],
                                        module_name=pack_mod,
                                        topic_query=topic.strip(),
                                        difficulty=difficulty,
                                        mcq_count=mcq_n,
                                        short_answer_count=sa_n,
                                        document_ids=selected_doc_ids,
                                    )
                                )
                                if out["status"] == "insufficient_evidence":
                                    st.warning(f"Insufficient evidence: {out['reason']}")
                                else:
                                    st.session_state["active_pack_id"] = out["pack_id"]
                                    st.session_state["pdf_target"] = None
                                    st.session_state["view"] = "studio"
                                    st.rerun()
                            except Exception as exc:
                                st.error(str(exc))

        with st.container(border=True):
            st.markdown(f"**Course Study Packs ({len(packs)})**")
            if not packs:
                st.caption("No study packs generated yet.")
            for p in packs:
                with st.container(border=True):
                    st.markdown(f"**{p['title']}**")
                    st.caption(
                        f"{p['module_name']} · {p['difficulty']} · Status: `{p['status']}` · v{p['version']}"
                    )
                    b1, b2 = st.columns(2)
                    if b1.button(
                        "Open Evidence Studio", key=f"studio_{p['id']}", use_container_width=True
                    ):
                        st.session_state["active_pack_id"] = p["id"]
                        st.session_state["pdf_target"] = None
                        st.session_state["view"] = "studio"
                        st.rerun()
                    if p["status"] == "published" and b2.button(
                        "Concept Analytics", key=f"ana_{p['id']}", use_container_width=True
                    ):
                        st.session_state["active_pack_id"] = p["id"]
                        st.session_state["view"] = "analytics"
                        st.rerun()

    st.divider()
    with st.expander("n8n Workflow Automation & Webhooks", expanded=False):
        n8n_stat = get_n8n_integration_status()
        status_label = (
            "Connected via Secrets"
            if n8n_stat["webhook_configured"]
            else "Not configured in Secrets"
        )
        hmac_label = "Enabled (HMAC-SHA256)" if n8n_stat["webhook_hmac_signing"] else "Unsigned"
        st.caption(
            f"Outbound Webhook: `{status_label}` · Signing: `{hmac_label}` · "
            f"Mastery Alert Threshold: `{n8n_stat['mastery_alert_threshold_pct']}%`"
        )
        override_val = st.text_input(
            "Session n8n Webhook URL Override (optional, e.g. n8n Test/Production URL)",
            value=st.session_state.get("n8n_override_url", ""),
            placeholder="https://your-n8n-instance/webhook/scholium-events",
            key="n8n_url_input",
        )
        st.session_state["n8n_override_url"] = override_val.strip()
        if st.button("Send Test Event to n8n (scholium.ping)", key="n8n_ping_btn"):
            receipt = run_async(
                svc_trigger_n8n_ping(
                    user_email=st.session_state["user"]["email"],
                    note=f"Ping from course {course['code']}",
                    webhook_url_override=st.session_state["n8n_override_url"] or None,
                )
            )
            st.session_state["n8n_last_receipt"] = receipt
            if not receipt.get("configured"):
                st.warning(
                    "Provide an n8n Webhook URL above or set `N8N_WEBHOOK_URL` in Streamlit Secrets."
                )
            elif receipt.get("delivered"):
                st.success(
                    f"Delivered `scholium.ping` to n8n (HTTP {receipt.get('status_code')}, {receipt.get('latency_ms')} ms)."
                )
            else:
                st.error(
                    f"n8n delivery failed ({receipt.get('error') or 'HTTP ' + str(receipt.get('status_code'))})."
                )
        st.caption(
            "Emits `study_pack.published` on publish and `quiz.submitted` (with page citations) on quiz submit. "
            "Import workflows from `infra/n8n/workflows/`."
        )


# ------------------------------------------------------------------ View 4: Split-Screen Evidence Studio
def _view_studio() -> None:
    user = st.session_state["user"]
    pack_id = st.session_state["active_pack_id"]
    pack = run_async(svc_get_pack_detail(pack_id, student_view=False))

    top_l, top_r = st.columns([3, 1.5])
    with top_l:
        if st.button("← Back to Course Hub", key="studio_back"):
            st.session_state["view"] = "hub"
            st.rerun()
    with top_r:
        if st.button(
            "Republish Updates" if pack["status"] == "published" else "Publish to Cohort",
            type="primary",
            disabled=pack["status"] in {"insufficient_evidence", "generating"},
            use_container_width=True,
        ):
            try:
                ver = run_async(
                    svc_publish_pack(
                        pack_id=pack_id,
                        user_id=user["id"],
                        webhook_url_override=st.session_state.get("n8n_override_url") or None,
                    )
                )
                st.success(f"Published Study Pack v{ver} to cohort.")
                st.rerun()
            except Exception as exc:
                st.error(str(exc))

    st.markdown(f"## {pack['title']} (`{pack['status']}` · v{pack['version']})")

    if pack["status"] == "insufficient_evidence":
        st.warning(pack["insufficient_reason"])
        return

    ev_map: dict[str, dict] = pack["evidence_chunks"]
    if st.session_state["pdf_target"] is None and ev_map:
        st.session_state["pdf_target"] = next(iter(ev_map.values()))

    col_edit, col_pdf = st.columns([1.25, 1.0], gap="medium")

    with col_edit:
        if pack["conflicts"]:
            st.error(f"Cross-Source Contradiction Radar ({len(pack['conflicts'])})")
            for c in pack["conflicts"]:
                with st.container(border=True):
                    st.markdown(f"**{c['topic']}** (`{c['resolution_status']}`)")
                    st.caption(c["description"])
                    ca = ev_map.get(c["chunk_a_id"])
                    cb = ev_map.get(c["chunk_b_id"])
                    ca_col, cb_col = st.columns(2)
                    if ca and ca_col.button(
                        f"Inspect Source A (p.{ca['page_number']})", key=f"ca_{c['id']}"
                    ):
                        st.session_state["pdf_target"] = ca
                        st.rerun()
                    if cb and cb_col.button(
                        f"Inspect Source B (p.{cb['page_number']})", key=f"cb_{c['id']}"
                    ):
                        st.session_state["pdf_target"] = cb
                        st.rerun()
                    note = st.text_input("Resolution Note", key=f"c_note_{c['id']}")
                    r1, r2, r3 = st.columns(3)
                    if r1.button("Use Source A", key=f"ra_{c['id']}", use_container_width=True):
                        run_async(
                            svc_resolve_conflict(
                                conflict_id=c["id"],
                                resolution_status="resolved_a",
                                instructor_note=note,
                            )
                        )
                        st.rerun()
                    if r2.button("Use Source B", key=f"rb_{c['id']}", use_container_width=True):
                        run_async(
                            svc_resolve_conflict(
                                conflict_id=c["id"],
                                resolution_status="resolved_b",
                                instructor_note=note,
                            )
                        )
                        st.rerun()
                    if r3.button("Mark Clarified", key=f"rc_{c['id']}", use_container_width=True):
                        run_async(
                            svc_resolve_conflict(
                                conflict_id=c["id"],
                                resolution_status="clarified",
                                instructor_note=note,
                            )
                        )
                        st.rerun()

        st.markdown(f"### Study Sections ({len(pack['sections'])})")
        for sec in pack["sections"]:
            with st.container(border=True):
                st.markdown(
                    f"**{sec['title']}** `{sec['block_type']}` {_badge_html(sec['verification_status'])}",
                    unsafe_allow_html=True,
                )
                st.write(sec["body_md"])
                if sec.get("verification_reason"):
                    st.caption(f"Verifier: {sec['verification_reason']}")

                cite_cols = st.columns(max(1, len(sec["cited_chunk_ids"])))
                for idx, cid in enumerate(sec["cited_chunk_ids"]):
                    ch = ev_map.get(cid)
                    if ch and cite_cols[idx].button(
                        f"Highlight {ch['document_name']} p.{ch['page_number']}",
                        key=f"sec_cite_{sec['id']}_{cid}",
                    ):
                        st.session_state["pdf_target"] = ch
                        st.rerun()

                with st.expander("Edit Section"):
                    new_t = st.text_input("Title", value=sec["title"], key=f"st_{sec['id']}")
                    new_b = st.text_area("Body", value=sec["body_md"], key=f"sb_{sec['id']}")
                    new_lock = st.checkbox(
                        "Lock section", value=sec["is_locked"], key=f"sl_{sec['id']}"
                    )
                    if st.button("Save Section", key=f"save_sec_{sec['id']}"):
                        run_async(
                            svc_update_section(
                                section_id=sec["id"],
                                title=new_t,
                                body_md=new_b,
                                is_locked=new_lock,
                            )
                        )
                        st.rerun()

        st.markdown(f"### Assessment Questions ({len(pack['questions'])})")
        for q in pack["questions"]:
            with st.container(border=True):
                st.markdown(
                    f"**Q{q['position']}** (`{q['question_type']}` · {q['difficulty']}) {_badge_html(q['verification_status'])}",
                    unsafe_allow_html=True,
                )
                if q["distractor_flags"]:
                    st.warning("Quality check: " + " · ".join(q["distractor_flags"]))
                st.write(q["prompt"])
                if q["options"]:
                    for opt in q["options"]:
                        prefix = "✅ " if opt["id"].upper() == q["correct_answer"].upper() else ""
                        st.markdown(f"- {prefix}**{opt['id']}.** {opt['text']}")
                else:
                    st.info(f"**Model Answer:** {q['correct_answer']}")
                if q["explanation"]:
                    st.caption(f"Explanation: {q['explanation']}")

                for cid in q["cited_chunk_ids"]:
                    ch = ev_map.get(cid)
                    if ch and st.button(
                        f"Highlight {ch['document_name']} p.{ch['page_number']}",
                        key=f"q_cite_{q['id']}_{cid}",
                    ):
                        st.session_state["pdf_target"] = ch
                        st.rerun()

                with st.expander("Edit / Regenerate Question"):
                    ep = st.text_area("Prompt", value=q["prompt"], key=f"qp_{q['id']}")
                    edited_opts = list(q["options"])
                    if q["question_type"] == "mcq" and len(edited_opts) == 4:
                        for i, opt in enumerate(edited_opts):
                            edited_opts[i] = {
                                "id": opt["id"],
                                "text": st.text_input(
                                    f"Option {opt['id']}",
                                    value=opt["text"],
                                    key=f"qo_{q['id']}_{opt['id']}",
                                ),
                            }
                        ea = st.selectbox(
                            "Correct Answer",
                            ["A", "B", "C", "D"],
                            index=["A", "B", "C", "D"].index(q["correct_answer"].upper())
                            if q["correct_answer"].upper() in {"A", "B", "C", "D"}
                            else 0,
                            key=f"qa_{q['id']}",
                        )
                    else:
                        ea = st.text_area(
                            "Model Answer", value=q["correct_answer"], key=f"qa_{q['id']}"
                        )
                    ee = st.text_area("Explanation", value=q["explanation"], key=f"qe_{q['id']}")
                    elock = st.checkbox("Lock question", value=q["is_locked"], key=f"ql_{q['id']}")
                    b_save, b_regen = st.columns(2)
                    if b_save.button(
                        "Save Question", key=f"save_q_{q['id']}", use_container_width=True
                    ):
                        run_async(
                            svc_update_question(
                                question_id=q["id"],
                                prompt=ep,
                                options=edited_opts,
                                correct_answer=ea,
                                explanation=ee,
                                is_locked=elock,
                            )
                        )
                        st.rerun()

                    inst = st.text_input("Regeneration instruction", key=f"reg_in_{q['id']}")
                    if b_regen.button(
                        "Regenerate Item",
                        disabled=q["is_locked"],
                        key=f"reg_btn_{q['id']}",
                        use_container_width=True,
                    ):
                        with st.spinner("Regenerating and re-verifying..."):
                            run_async(
                                svc_regenerate_question(question_id=q["id"], instruction=inst)
                            )
                        st.rerun()

    with col_pdf, st.container(border=True):
        st.markdown("**PDF Evidence Proof Canvas**")
        target = st.session_state["pdf_target"]
        if not target:
            st.info("Click any citation button on the left to inspect highlighted PDF evidence.")
        else:
            st.caption(
                f"**{target['document_name']}** · Page {target['page_number']}"
                + (f" · {target['section_title']}" if target.get("section_title") else "")
            )
            try:
                pdf_bytes = fetch_pdf_bytes_cached(target["document_id"], target["s3_key"])
                bbox_tuple = tuple(tuple(float(x) for x in r) for r in (target.get("bboxes") or []))
                img_bytes = render_pdf_page_png(pdf_bytes, target["page_number"], bbox_tuple)
                st.image(img_bytes, use_container_width=True)
            except Exception as exc:
                st.error(f"Could not render PDF page: {exc}")


# ------------------------------------------------------------------ View 5: Student Learn & Quiz
def _view_learn() -> None:
    user = st.session_state["user"]
    pack_id = st.session_state["active_pack_id"]
    if st.button("← Back to Course", key="learn_back"):
        st.session_state["view"] = "hub"
        st.rerun()

    pack = run_async(svc_get_pack_detail(pack_id, student_view=True))
    st.markdown(f"## {pack['title']}")
    st.caption(f"{pack['module_name']} · {pack['difficulty']} · v{pack['version']}")

    tab_notes, tab_quiz = st.tabs(
        [f"Study Notes ({len(pack['sections'])})", f"Practice Quiz ({len(pack['questions'])})"]
    )
    with tab_notes:
        ev_map = pack["evidence_chunks"]
        for sec in pack["sections"]:
            with st.container(border=True):
                st.caption(sec["block_type"].upper())
                st.markdown(f"#### {sec['title']}")
                st.write(sec["body_md"])
                sources = [
                    f"{ev_map[cid]['document_name']} p.{ev_map[cid]['page_number']}"
                    for cid in sec["cited_chunk_ids"]
                    if cid in ev_map
                ]
                if sources:
                    st.caption("Sources: " + " · ".join(sources))

    with tab_quiz:
        attempt = run_async(svc_get_or_start_attempt(pack_id=pack_id, student_id=user["id"]))
        questions = pack["questions"]
        if attempt["status"] == "submitted":
            c1, c2 = st.columns([3, 1])
            c1.success(
                f"Quiz Score: **{attempt['score']} / {attempt['max_score']}** MCQs Correct (Graded Server-Side)"
            )
            if c2.button("Retake Quiz", key="retake_quiz_btn", use_container_width=True):
                run_async(
                    svc_get_or_start_attempt(pack_id=pack_id, student_id=user["id"], force_new=True)
                )
                st.session_state["quiz_answers"] = {}
                st.session_state["quiz_idx"] = 0
                st.rerun()
            for r in attempt["results"]:
                with st.container(border=True):
                    badge = (
                        "✅ Correct"
                        if r["is_correct"] is True
                        else ("❌ Incorrect" if r["is_correct"] is False else "Short Answer")
                    )
                    st.markdown(f"**Q{r['position']}** · {badge}")
                    st.write(r["prompt"])
                    st.caption(
                        f"Your response: `{r['student_response'] or '(blank)'}` · Expected: `{r['correct_answer']}`"
                    )
                    if r["explanation"]:
                        st.info(r["explanation"])
            return

        if not questions:
            st.info("No questions in this study pack.")
            return

        ans_dict: dict[str, str] = st.session_state["quiz_answers"]
        if not ans_dict and attempt["saved_answers"]:
            ans_dict.update(attempt["saved_answers"])

        idx = max(0, min(st.session_state["quiz_idx"], len(questions) - 1))
        st.progress((idx + 1) / len(questions), text=f"Question {idx + 1} of {len(questions)}")
        q = questions[idx]
        with st.container(border=True):
            st.caption(f"{q['question_type'].upper()} · {q['difficulty']}")
            st.markdown(f"#### {q['prompt']}")
            if q["options"]:
                opts = [o["id"] for o in q["options"]]
                opt_map = {o["id"]: f"{o['id']}. {o['text']}" for o in q["options"]}
                curr = ans_dict.get(q["id"])
                choice = st.radio(
                    "Select your answer:",
                    opts,
                    format_func=lambda k: opt_map.get(k, k),
                    index=opts.index(curr) if curr in opts else None,
                    key=f"lq_radio_{q['id']}",
                )
                if choice:
                    ans_dict[q["id"]] = choice
            else:
                txt = st.text_area(
                    "Your response", value=ans_dict.get(q["id"], ""), key=f"lq_txt_{q['id']}"
                )
                if txt.strip():
                    ans_dict[q["id"]] = txt.strip()

        n1, n2, n3 = st.columns([1, 1, 1.5])
        if n1.button("Previous", disabled=idx == 0, use_container_width=True):
            st.session_state["quiz_idx"] = idx - 1
            st.rerun()
        if n2.button("Next", disabled=idx >= len(questions) - 1, use_container_width=True):
            st.session_state["quiz_idx"] = idx + 1
            st.rerun()
        if n3.button("Submit Quiz", type="primary", use_container_width=True):
            run_async(
                svc_submit_attempt(
                    attempt_id=attempt["attempt_id"],
                    student_id=user["id"],
                    answers=ans_dict,
                    webhook_url_override=st.session_state.get("n8n_override_url") or None,
                )
            )
            st.rerun()


# ------------------------------------------------------------------ View 6: Concept Analytics
def _view_analytics() -> None:
    pack_id = st.session_state["active_pack_id"]
    if st.button("← Back to Course Hub", key="ana_back"):
        st.session_state["view"] = "hub"
        st.rerun()

    data = run_async(svc_get_analytics(pack_id))
    st.markdown("## Concept-Gap Mastery Analytics")
    m1, m2 = st.columns(2)
    m1.metric("Submitted Attempts", data["total_submitted_attempts"])
    m2.metric("Average MCQ Score", f"{data['average_mcq_score_pct']}%")

    st.markdown("### Mastery by Source Page & Section (Lowest First)")
    if not data["concept_gaps"]:
        st.info("No submitted MCQ attempts recorded yet.")
    for g in data["concept_gaps"]:
        st.markdown(
            f"**{g['document_name']} · p.{g['page_number']} — {g['section_title']}**: "
            f"`{g['accuracy_pct']}%` ({g['attempts_count']} responses)"
        )
        st.progress(max(0.02, min(1.0, g["accuracy_pct"] / 100.0)))

    st.markdown("### Question & Distractor Distribution")
    for q in data["question_breakdown"]:
        with st.container(border=True):
            st.markdown(
                f"**Q{q['position']}** (`{q['question_type']}`) · Accuracy: `{q['accuracy_pct'] if q['accuracy_pct'] is not None else 'N/A'}%`"
            )
            st.write(q["prompt"])
            if q["option_distribution"]:
                st.caption(
                    "Picks: " + " · ".join(f"{k}: {v}" for k, v in q["option_distribution"].items())
                )


# ------------------------------------------------------------------ Router
_render_header()
can_boot = _render_cloud_diagnostics_banner()
if not can_boot:
    st.stop()

try:
    ensure_schema_initialized()
except Exception as exc:
    st.error(
        f"**Database Initialization Failed (`{type(exc).__name__}`):** Unable to connect to PostgreSQL "
        "or initialize `pgvector` tables. Verify `DATABASE_URL`, ensure `pgvector` is supported, and "
        "use an IPv4 host (such as Neon or Supabase Pooler) in **Manage app → Settings → Secrets**."
    )
    if st.button("Retry Connection", key="retry_init_btn", type="primary"):
        reset_db_connections()
        st.rerun()
    st.stop()

if not st.session_state["user"]:
    _view_auth()
else:
    view = st.session_state["view"]
    if view == "hub" and st.session_state["active_course"]:
        _view_hub()
    elif view == "studio" and st.session_state["active_pack_id"]:
        _view_studio()
    elif view == "learn" and st.session_state["active_pack_id"]:
        _view_learn()
    elif view == "analytics" and st.session_state["active_pack_id"]:
        _view_analytics()
    else:
        _view_courses()
