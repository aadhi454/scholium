# Scholium Security & Privacy Model

1. **Course-Scoped RBAC:** JWT tokens authenticate `User` records via Argon2id password hashes (`argon2-cffi`). Every course/corpus/studio/assessment endpoint enforces `CourseMembership` (`instructor` / `ta` vs `student`).
2. **Draft & Answer-Key Isolation:**
   - Students receive `403 Forbidden` on unpublished packs and on studio endpoints (`/v1/packs/{id}`).
   - `GET /v1/packs/{id}/learn` and active `in_progress` attempts omit `correct_answer` and `explanation` completely; grading happens server-side on `POST /v1/attempts/{id}/submit`.
3. **Private Object Storage:** PDFs are stored in private S3/MinIO buckets (or an isolated local directory) and served exclusively via short-lived pre-signed / HMAC-SHA256-signed URLs.
4. **Prompt-Injection Boundaries:** Source passages injected into LLM prompts are wrapped in `<source_passage>` XML boundaries with explicit instructions treating PDF content strictly as untrusted data.
