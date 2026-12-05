"""Signed outbound webhook dispatcher and inbound token verification for n8n."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import httpx

from scholium_api.config import Settings, get_settings

logger = logging.getLogger("scholium.n8n")


def _validate_webhook_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("n8n webhook URL must be an http:// or https:// URL.")
    return url.strip()


def sign_webhook_payload(raw_body: bytes, secret: str) -> str:
    """Compute X-Scholium-Signature header value (sha256=<hex>)."""
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_n8n_inbound_token(provided_token: str | None, settings: Settings | None = None) -> bool:
    """Constant-time validation of inbound n8n automation token."""
    cfg = settings or get_settings()
    expected = cfg.n8n_ingest_token.get_secret_value() if cfg.n8n_ingest_token else ""
    if not expected or not provided_token:
        return False
    return hmac.compare_digest(provided_token.strip(), expected.strip())


async def emit_n8n_event(
    *,
    event_type: str,
    payload: dict[str, Any],
    settings: Settings | None = None,
    webhook_url_override: str | None = None,
) -> dict[str, Any]:
    """Dispatch an event payload to n8n with optional HMAC signature; never raises on network failure."""
    cfg = settings or get_settings()
    target = (webhook_url_override or cfg.n8n_webhook_url or "").strip()
    if not target:
        return {"configured": False, "delivered": False, "event": event_type}

    try:
        clean_url = _validate_webhook_url(target)
    except ValueError as exc:
        logger.warning("Skipping invalid n8n webhook URL: %s", exc)
        return {
            "configured": True,
            "delivered": False,
            "event": event_type,
            "error": str(exc),
        }

    envelope = {
        "event": event_type,
        "source": "scholium",
        "timestamp": datetime.now(UTC).isoformat(),
        "data": payload,
    }
    raw_body = json.dumps(envelope, default=str).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Scholium-Webhook/1.0",
        "X-Scholium-Event": event_type,
    }
    if cfg.n8n_webhook_secret:
        headers["X-Scholium-Signature"] = sign_webhook_payload(
            raw_body, cfg.n8n_webhook_secret.get_secret_value()
        )

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
            resp = await client.post(clean_url, content=raw_body, headers=headers)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        delivered = 200 <= resp.status_code < 300
        if not delivered:
            logger.warning(
                "n8n webhook returned HTTP %s for event '%s'", resp.status_code, event_type
            )
        return {
            "configured": True,
            "delivered": delivered,
            "status_code": resp.status_code,
            "latency_ms": latency_ms,
            "event": event_type,
        }
    except Exception as exc:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 1)
        logger.warning("n8n webhook dispatch failed (%s): %s", event_type, type(exc).__name__)
        return {
            "configured": True,
            "delivered": False,
            "latency_ms": latency_ms,
            "event": event_type,
            "error": type(exc).__name__,
        }


def build_pack_published_payload(
    *,
    pack_id: str,
    course_id: str,
    module_name: str,
    title: str,
    version: int,
    published_by: str,
    published_at: datetime | None,
) -> dict[str, Any]:
    return {
        "pack_id": pack_id,
        "course_id": course_id,
        "module_name": module_name,
        "title": title,
        "version": version,
        "published_by": published_by,
        "published_at": published_at.isoformat() if published_at else None,
    }


def build_quiz_submitted_payload(
    *,
    attempt_id: str,
    pack_id: str,
    student_id: str,
    score: float,
    max_score: float,
    threshold_pct: float,
    weak_questions: list[dict[str, Any]],
) -> dict[str, Any]:
    score_pct = round((score / max_score) * 100.0, 1) if max_score > 0 else 100.0
    return {
        "attempt_id": attempt_id,
        "pack_id": pack_id,
        "student_id": student_id,
        "score": score,
        "max_score": max_score,
        "score_pct": score_pct,
        "threshold_pct": threshold_pct,
        "below_threshold": max_score > 0 and score_pct < threshold_pct,
        "weak_questions": weak_questions,
    }
