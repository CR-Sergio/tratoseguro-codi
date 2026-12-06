"""POST /webhooks/pey. Verify the Standard Webhooks signature on the raw body, re-check the payment
with pey, then apply ChargeSettled once (dedupe on webhook-id AND pey transactionId, in the same
DynamoDB transaction as the state change).

Status codes: 401 bad signature, 400 signed but malformed, 500 when pey or DynamoDB fail (pey retries), 200 otherwise,
including duplicates and payments we park for ops: a 4xx would make pey retry a fact we already hold.
"""

from __future__ import annotations

import base64
import json
import logging
from decimal import Decimal
from typing import Any

from trato.adapters.webhooks import WebhookError, verify
from trato.domain.model import ChargeSettled, NoOp, Rejected
from trato.domain.money import MoneyError, mxn_from_decimal
from trato.handlers import wiring
from trato.service import Applied, NotFound, apply

logger = logging.getLogger(__name__)


def _ok(note: str) -> dict[str, Any]:
    return {"statusCode": 200, "body": json.dumps({"result": note})}


def _text(payload: dict[str, Any], key: str) -> str:
    value = payload.get(key)
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)  # pey's payload shape is unconfirmed: a numeric id is still an id
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} missing")
    return value


def _amount(payload: dict[str, Any]) -> Any:
    """The webhook's claim; anything unreadable is None, which the pey re-check then treats as a mismatch."""
    try:
        return mxn_from_decimal(Decimal(str(payload["amount"])))
    except (KeyError, ArithmeticError, MoneyError, ValueError):
        return None


def handler(event: dict[str, Any], _context: object = None) -> dict[str, Any]:
    deps = wiring.get()
    raw = event.get("body") or ""
    body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    try:
        hook = verify(deps.webhook_secret, event.get("headers", {}), body, deps.now_ms() // 1000)
    except WebhookError as e:
        return {"statusCode": 401, "body": json.dumps({"error": str(e)})}

    try:
        payload = json.loads(hook.body, parse_float=Decimal)
        if not isinstance(payload, dict):
            raise ValueError("payload is not a JSON object")
        if payload.get("type") != "codi.qr.payment_received":
            return _ok(f"ignored {payload.get('type')}")
        qr_id, tx_id = _text(payload, "codiQrId"), _text(payload, "transactionId")
    except (ValueError, ArithmeticError, RecursionError) as e:  # a signed but malformed fact: retrying cannot fix it
        logger.warning("malformed pey webhook %s: %s", hook.webhook_id, type(e).__name__)
        deps.store.record_unmatched(hook.webhook_id, "MALFORMED", hook.body.decode(errors="replace"))
        return {"statusCode": 400, "body": json.dumps({"error": "malformed webhook"})}

    found = deps.store.deal_for_charge(qr_id)
    if found is None:
        deps.store.record_unmatched(tx_id, "UNKNOWN_QR", hook.body.decode())
        return _ok("unmatched")

    # The webhook is a hint. The amount we credit comes from pey's own record of the transaction.
    tx = deps.pey.get_transaction(tx_id)
    webhook_amount = _amount(payload)
    if tx.status != "PAID" or tx.payable_id not in (None, qr_id) or tx.amount != webhook_amount:
        deps.store.record_unmatched(tx_id, "RECHECK_MISMATCH", hook.body.decode())
        return _ok("recheck mismatch")

    result = apply(
        deps.store,
        found[0],
        ChargeSettled(tx_id, qr_id, tx.amount),
        "SYSTEM",
        deps.now_ms(),
        dedupe=(f"WEBHOOK#{hook.webhook_id}", f"PEYTX#{tx_id}"),
    )
    match result:
        case Applied():
            return _ok(result.event)
        case NotFound():
            deps.store.record_unmatched(tx_id, "DEAL_MISSING", hook.body.decode())
            return _ok("unmatched")
        case NoOp():
            return _ok(f"noop {result.why}")
        case Rejected():
            deps.store.record_unmatched(tx_id, result.code, hook.body.decode())
            return _ok(f"parked {result.code}")
