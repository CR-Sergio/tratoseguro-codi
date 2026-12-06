"""Standard Webhooks verification (https://www.standardwebhooks.com), as pey signs its webhooks.

signature = base64(HMAC-SHA256(base64decode(secret minus "whsec_"), f"{id}.{timestamp}.{raw_body}"))
Header `webhook-signature` holds space-separated `v1,<sig>` entries; any one may match.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass

TOLERANCE_S = 5 * 60


class WebhookError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class VerifiedWebhook:
    webhook_id: str
    timestamp: int
    body: bytes


def _key(secret: str) -> bytes:
    try:
        return base64.b64decode(secret.removeprefix("whsec_"))
    except binascii.Error as e:
        raise WebhookError("the webhook secret is not valid base64") from e


def sign(secret: str, webhook_id: str, timestamp: int, body: bytes) -> str:
    """Used by tests and the local simulator to produce what pey would send."""
    msg = f"{webhook_id}.{timestamp}.".encode() + body
    return "v1," + base64.b64encode(hmac.new(_key(secret), msg, hashlib.sha256).digest()).decode()


def verify(secret: str, headers: Mapping[str, str], body: bytes, now_s: int) -> VerifiedWebhook:
    h = {k.lower(): v for k, v in headers.items()}
    webhook_id, ts, sigs = h.get("webhook-id"), h.get("webhook-timestamp"), h.get("webhook-signature")
    if not webhook_id or not ts or not sigs:
        raise WebhookError("missing webhook-id, webhook-timestamp or webhook-signature")
    try:
        timestamp = int(ts)
    except ValueError as e:
        raise WebhookError("webhook-timestamp is not an integer") from e
    if abs(now_s - timestamp) > TOLERANCE_S:
        raise WebhookError("webhook-timestamp outside the 5 minute tolerance (replay?)")
    expected = sign(secret, webhook_id, timestamp, body).encode()
    for candidate in sigs.split(" "):
        if candidate.startswith("v1,") and hmac.compare_digest(candidate.encode(), expected):
            return VerifiedWebhook(webhook_id, timestamp, body)
    raise WebhookError("no v1 signature matches")
