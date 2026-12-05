# Scholium × n8n Workflow Integration

Scholium integrates bidirectionally with **n8n** using signed outbound webhooks and token-authenticated inbound automation endpoints.

## Included Workflow Blueprints (`infra/n8n/workflows/`)

| Workflow File | Direction | Trigger & Purpose |
| :--- | :--- | :--- |
| [`01_scholium_event_router.json`](workflows/01_scholium_event_router.json) | Scholium → n8n | Webhook `/webhook/scholium-events` routing `study_pack.published`, `quiz.submitted` (`below_threshold` mastery gap alerts with cited PDF chunks), and `scholium.ping`. |
| [`02_external_pdf_to_scholium.json`](workflows/02_external_pdf_to_scholium.json) | n8n → Scholium | Downloads external PDFs (swap Trigger node for Google Drive / Gmail / Slack) and queues ingestion via `POST /v1/integrations/n8n/ingest-pdf`. |
| [`03_weekly_mastery_digest.json`](workflows/03_weekly_mastery_digest.json) | n8n → Scholium | Runs weekly (`scheduleTrigger`), pulls `GET /v1/integrations/n8n/courses/{course_id}/mastery-digest`, and formats page-level remediation summaries. |

## Setup Options

### Option 1 — Local Full Stack via Docker Compose
1. Launch all services including `n8n` (`http://localhost:5678`):
   ```bash
   export JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
   export N8N_INGEST_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
   docker compose -f infra/docker-compose.yml up --build -d
   ```
2. Open `http://localhost:5678`, complete initial n8n setup, click **Workflows → Import from File**, and import the JSON files from `infra/n8n/workflows/`.
3. Activate **Scholium 01 — Event Router** so `/webhook/scholium-events` is live (`http://n8n:5678/webhook/scholium-events` inside Docker).

### Option 2 — Connect n8n Cloud (or Tunnel) to Streamlit Community Cloud
Streamlit Community Cloud runs Python only, so run n8n on **n8n Cloud** (`app.n8n.cloud`) or Docker:
1. Import [`01_scholium_event_router.json`](workflows/01_scholium_event_router.json) into n8n and copy the **Webhook URL** (`Test` or `Production` URL).
2. Either:
   - Paste it directly into **Course Hub → n8n Workflow Automation & Webhooks → Session n8n Webhook URL Override** on [`https://scholium-studio.streamlit.app/`](https://scholium-studio.streamlit.app/) and click **Send Test Event to n8n (`scholium.ping`)**, OR
   - Set `N8N_WEBHOOK_URL` (and optional `N8N_WEBHOOK_SECRET` for `X-Scholium-Signature` HMAC-SHA256 verification) inside Streamlit **Manage app → Settings → Secrets**.
