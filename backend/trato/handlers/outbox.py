"""DynamoDB Streams consumer for OUTBOX# items (filtered in CDK). At-least-once, in order per deal.
Each effect is idempotent: it checks the deal before calling out, or uses a deterministic id."""

from __future__ import annotations

import json
import logging
import sys
from typing import Any, assert_never, cast

from boto3.dynamodb.types import TypeDeserializer

from trato.codec import decode
from trato.domain.model import (
    AwaitingFunds,
    Charge,
    ChargeIssued,
    Notify,
    OutboxEffect,
    PayoutConfirmed,
    RequestCodiCharge,
    RequestPayout,
    ScheduleTimer,
    TimerFired,
)
from trato.handlers import receipt, wiring
from trato.notices import compose
from trato.ports import PEY_MIN_QR_S, Mail
from trato.service import apply

log = logging.getLogger(__name__)
SCHEDULER_LEAD_MS = 60_000
_de = TypeDeserializer()


def _notify(deps: wiring.Deps, deal_id: str, effect: Notify) -> None:
    """Email the account linked to that party, if it has an address. Best effort: a missing account, a missing
    address or a failed send never fails the effect, and the log carries neither address nor content."""
    try:
        loaded = deps.store.load(deal_id)
        if loaded is None:
            return
        deal = loaded[0]
        for account_id, party in deps.store.load_accounts(deal_id).items():
            account = deps.accounts.get(account_id) if party == effect.to else None
            if account is None or not account.email:
                continue
            link = f"{deps.web_origin}/#/trato/{deal_id}"
            details = receipt.mail_text(deal) if effect.template == "RECEIPT" else ""
            sealed = deal.terms.contract is not None
            subject, body = compose(effect.template, deal.terms.title, deal.terms.amount, link, details, sealed)
            deps.mailer.send(Mail(account.email, subject, body))
    except Exception as e:
        sys.stderr.write(f"notice not sent: {deal_id} {effect.template} {type(e).__name__}\n")


def run_effect(deal_id: str, effect: OutboxEffect) -> None:
    deps = wiring.get()
    match effect:
        case RequestCodiCharge():
            # pey has no idempotency key: skip if a QR is already attached, so a retry never makes a second one.
            loaded = deps.store.load(deal_id)
            if loaded is None or not isinstance(loaded[0].state, AwaitingFunds) or loaded[0].state.charge is not None:
                return
            now = deps.now_ms()
            # The QR never outlives the deal: cap its life at the funding deadline, whenever this outbox runs.
            # Whole seconds, rounded down, so pey's expiry is never after the deadline.
            expires_in_s = min(effect.expires_in_s, (loaded[0].state.funding_deadline - now) // 1000)
            if expires_in_s < PEY_MIN_QR_S:
                return  # pey would stretch the QR past the deadline; the FUNDING timer expires the deal
            qr = deps.pey.create_qr(effect.amount, effect.concept, expires_in_s, {"dealId": deal_id})
            charge = Charge(qr.qr_id, qr.qr_string, now + expires_in_s * 1000)
            apply(deps.store, deal_id, ChargeIssued(charge, qr.qr_image), "SYSTEM", now)
        case ScheduleTimer():
            now = deps.now_ms()
            if effect.at <= now:
                # EventBridge Scheduler rejects at() in the past, which would fail and retry this batch
                # forever (an outbox retried late, or DEMO_HOUR_MS in minutes). The deadline has passed, so fire now.
                apply(deps.store, deal_id, TimerFired(effect.timer), "SYSTEM", now)
                return
            # A timer that fires up to a minute late is harmless (the deal's own deadline decides); one
            # scheduled a few ms ahead can be in the past by the time the API call lands.
            at = max(effect.at, now + SCHEDULER_LEAD_MS)
            deps.scheduler.schedule(f"{deal_id}-{effect.timer}-{effect.at}", at, deal_id, effect.timer)
        case RequestPayout():
            payout_id = deps.payout.pay(deal_id, effect.leg)
            apply(deps.store, deal_id, PayoutConfirmed(payout_id), "SYSTEM", deps.now_ms())
        case Notify():
            _notify(deps, deal_id, effect)
        case _:
            assert_never(effect)


def handler(event: dict[str, Any], _context: object = None) -> dict[str, Any]:
    failures: list[dict[str, str]] = []
    for record in event.get("Records", []):
        image = {k: _de.deserialize(v) for k, v in record["dynamodb"]["NewImage"].items()}
        try:
            effect = cast(OutboxEffect, decode(json.loads(image["effect"])))
            run_effect(str(image["dealId"]), effect)
        except Exception:
            log.exception("outbox effect failed: %s %s", image.get("pk"), image.get("sk"))
            failures.append({"itemIdentifier": record["dynamodb"]["SequenceNumber"]})
            break  # keep per-deal order: retry from the first failure
    return {"batchItemFailures": failures}
