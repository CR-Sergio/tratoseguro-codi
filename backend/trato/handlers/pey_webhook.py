"""POST /webhooks/pey. Verify the Standard Webhooks signature on the raw body, re-check the payment
with pey, then apply ChargeSettled once (dedupe on webhook-id AND pey transactionId, in the same
DynamoDB transaction as the state change).

Status codes: 401 bad signature, 500 when pey or DynamoDB fail (pey retries), 200 otherwise,
including duplicates and payments we park for ops: a 4xx would make pey retry a fact we already hold.
"""

from __future__ import annotations

import base64
import json
from decimal import Decimal
from typing import Any

from trato.adapters.webhooks import WebhookError, verify
from trato.domain.model import ChargeSettled, NoOp, Rejected
from trato.domain.money import MoneyError, mxn_from_decimal
from trato.handlers import wiring
from trato.service import Applied, NotFound, apply


def _ok(note: str) -> dict[str, Any]:
    return {"statusCode": 200, "body": json.dumps({"result": note})}


def handler(event: dict[str, Any], _context: object = None) -> dict[str, Any]:
    deps = wiring.get()
    raw = event.get("body") or ""
    body = base64.b64decode(raw) if event.get("isBase64Encoded") else raw.encode()
    try:
        hook = verify(deps.webhook_secret, event.get("headers", {}), body, deps.now_ms() // 1000)
    except WebhookError as e:
        return {"statusCode": 401, "body": json.dumps({"error": str(e)})}

    payload: dict[str, Any] = json.loads(hook.body, parse_float=Decimal)
    if payload.get("type") != "codi.qr.payment_received":
        return _ok(f"ignored {payload.get('type')}")
    qr_id, tx_id = str(payload["codiQrId"]), str(payload["transactionId"])

    found = deps.store.deal_for_charge(qr_id)
    if found is None:
        deps.store.record_unmatched(tx_id, "UNKNOWN_QR", hook.body.decode())
        return _ok("unmatched")

    # The webhook is a hint. The amount we credit comes from pey's own record of the transaction.
    tx = deps.pey.get_transaction(tx_id)
    try:
        webhook_amount = mxn_from_decimal(Decimal(str(payload["amount"])))
    except MoneyError:
        webhook_amount = None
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
            # LATE_FUNDS_UNHANDLED lands here until F-10: money arrived, ops must see it.
            deps.store.record_unmatched(tx_id, result.code, hook.body.decode())
            return _ok(f"parked {result.code}")
