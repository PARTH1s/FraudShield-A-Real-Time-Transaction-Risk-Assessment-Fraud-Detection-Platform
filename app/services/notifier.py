"""Sends alert notifications as a signed JSON POST (a webhook).

The receiver can check the request really came from us:

    signature = hex(HMAC-SHA256(secret, f"{timestamp}.{body}"))
    header    X-FraudShield-Signature: t={timestamp},v1={signature}

Signing the timestamp too means an old request can't be replayed later unnoticed.
Delivery is at-least-once: retries can deliver the same alert twice, so receivers should
de-duplicate on the `event_id` field.
"""

import hashlib
import hmac
import json
import logging
import time
from typing import Any

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)


class NotificationError(Exception):
    pass


def sign(secret: str, timestamp: int, body: bytes) -> str:
    message = f"{timestamp}.".encode() + body
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


class WebhookNotifier:
    def __init__(self, settings: Settings, client: httpx.Client | None = None):
        self.settings = settings
        self.client = client

    def send(self, payload: dict[str, Any]) -> None:
        url = self.settings.alert_webhook_url
        if not url:
            logger.warning("Fraud alert (no webhook configured): %s", payload)
            return

        body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "FraudShield-Alerts/1"}
        if self.settings.alert_webhook_secret:
            ts = int(time.time())
            headers["X-FraudShield-Signature"] = (
                f"t={ts},v1={sign(self.settings.alert_webhook_secret, ts, body)}"
            )
        try:
            client = self.client or httpx.Client(
                timeout=self.settings.alert_webhook_timeout_seconds
            )
            try:
                response = client.post(url, content=body, headers=headers)
            finally:
                if self.client is None:
                    client.close()
        except httpx.HTTPError as exc:
            raise NotificationError(f"Webhook request failed: {exc}") from exc
        if response.status_code >= 300:
            raise NotificationError(f"Webhook answered {response.status_code}")
