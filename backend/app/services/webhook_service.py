import hmac
import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Dict, Any, Optional
from urllib.parse import urlparse

import httpx

from app.core.config import settings

logger = logging.getLogger("webhook_service")

def generate_webhook_signature(payload_bytes: bytes, secret: str) -> str:
    """Generates HMAC-SHA256 signature for webhook payload verification."""
    return hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()

async def dispatch_document_approved_webhook(
    tenant_id: str,
    document_id: str,
    document_data: Dict[str, Any],
    webhook_url: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Signs and sends a 'document.approved' event.
    Sends only when WEBHOOK_DISPATCH_ENABLED is on, the host is in WEBHOOK_ALLOWED_HOSTS
    and a signing secret is configured. Never follows redirects.
    """
    now = datetime.now(timezone.utc).isoformat()
    result = {
        "dispatched": False,
        "reason": None,
        "event": "document.approved",
        "document_id": document_id,
        "signature": None,
        "timestamp": now,
        "target_url": webhook_url,
    }
    secret = settings.WEBHOOK_SIGNING_SECRET or ""
    allowed = {h.strip().lower() for h in settings.WEBHOOK_ALLOWED_HOSTS.split(",") if h.strip()}

    if not webhook_url:
        result["reason"] = "no_webhook_endpoint_configured"
    elif not settings.WEBHOOK_DISPATCH_ENABLED:
        result["reason"] = "webhook_dispatch_disabled"
    elif not secret:
        result["reason"] = "webhook_signing_secret_missing"
    else:
        parsed = urlparse(webhook_url)
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in allowed:
            result["reason"] = "webhook_host_not_allowed"
    if result["reason"]:
        logger.info(f"Webhook for document {document_id} not sent: {result['reason']}")
        return result

    body = json.dumps(
        {
            "event": "document.approved",
            "tenant_id": tenant_id,
            "document_id": document_id,
            "timestamp": now,
            "data": document_data,
        },
        sort_keys=True,
    ).encode("utf-8")
    result["signature"] = f"sha256={generate_webhook_signature(body, secret)}"
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=False) as client:
            resp = await client.post(
                webhook_url,
                content=body,
                headers={"Content-Type": "application/json", "X-DocIntel-Signature": result["signature"]},
            )
        result["dispatched"] = 200 <= resp.status_code < 300
        result["reason"] = "delivered" if result["dispatched"] else f"http_{resp.status_code}"
    except Exception as e:
        result["reason"] = "delivery_failed"
        logger.warning(f"Webhook delivery failed for document {document_id}: {type(e).__name__}")
    return result
