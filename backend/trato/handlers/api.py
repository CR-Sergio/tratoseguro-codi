"""HTTP API (API Gateway v2 payload). Parties act through capability tokens. Creating a deal returns the
seller's token and a one-time buyer invite; the buyer's token is minted only when the invite is
redeemed (`POST /deals/<id>/join`), once. The CoDi charge is shown only to the buyer token, so money
enters a deal only from whoever redeemed the invite: if the seller redeems it himself, the only payer
left is the seller. Tokens are capabilities, not identities. Bodies are parsed here, at the boundary."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from trato.domain.edges import public_status
from trato.domain.ledger import balances
from trato.domain.model import (
    AwaitingFunds,
    Closed,
    ConfirmHandover,
    Deal,
    DealInput,
    Draft,
    FundedInPerson,
    IssueHandoverPass,
    NoOp,
    PartiallySigned,
    Party,
    Propose,
    Proposed,
    Rejected,
    Settling,
    Sign,
    Terms,
)
from trato.domain.money import MoneyError, parse_mxn, to_decimal_string
from trato.domain.transition import pass_hash
from trato.handlers import wiring
from trato.service import Applied, NotFound, apply

DISCLAIMER = (
    "Prototipo académico. No capta ni custodia recursos del público; las pruebas usan montos simbólicos "
    "en cuentas propias del equipo; una operación real requeriría un socio autorizado conforme a la Ley Fintech."
)


def _resp(status: int, body: dict[str, Any]) -> dict[str, Any]:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def view(deal: Deal, viewer: Party | None) -> dict[str, Any]:
    """What `viewer` may see. The charge is a bearer payment instrument: only the buyer gets it."""
    deps = wiring.get()
    s = deal.state
    out: dict[str, Any] = {
        "dealId": deal.id,
        "status": public_status(s),
        "state": type(s).__name__,
        "version": deal.version,
        "title": deal.terms.title,
        "amount": to_decimal_string(deal.terms.amount),
        "disclaimer": DISCLAIMER,
        "events": deps.store.events(deal.id),
        "ledger": {k: to_decimal_string(v) for k, v in balances(deps.store.ledger(deal.id)).items()},
    }
    out["you"] = viewer
    if isinstance(s, Proposed):
        out["termsHash"], out["signedBy"], out["deadline"] = s.terms_hash, [], s.expires_at
    if isinstance(s, PartiallySigned):
        out["termsHash"], out["signedBy"], out["deadline"] = s.terms_hash, [s.first.party], s.expires_at
    if isinstance(s, AwaitingFunds):
        out["termsHash"], out["received"] = s.terms_hash, to_decimal_string(s.received)
        out["due"], out["deadline"] = to_decimal_string(s.due), s.funding_deadline
        if s.charge is not None and viewer == "BUYER":
            indexed = deps.store.deal_for_charge(s.charge.qr_id)
            qr_image = None if indexed is None else indexed[1]
            out["charge"] = {
                "qrId": s.charge.qr_id,
                "qrString": s.charge.qr_string,
                "qrImage": qr_image,
                "expiresAt": s.charge.expires_at,
            }
    if isinstance(s, FundedInPerson):
        out["deadline"], out["passIssued"] = s.meetup_deadline, s.pass_hash is not None
    if isinstance(s, Settling | Closed):
        st = s.settlement
        out["settlement"] = {
            "toSeller": to_decimal_string(st.to_seller),
            "toBuyer": to_decimal_string(st.to_buyer),
            "reason": st.reason,
        }
    if isinstance(s, Settling):
        out["release"] = "SIMULATED (modelo C)"
    return out


def _create(body: dict[str, Any]) -> dict[str, Any]:
    deps = wiring.get()
    try:
        amount = parse_mxn(str(body["amount"]))
        title = str(body["title"]).strip()[:80]
    except (KeyError, MoneyError) as e:
        return _resp(400, {"error": f"bad request: {e}"})
    now = deps.now_ms()
    deal = Deal(deps.new_id(), 0, now, Terms(title, amount, "IN_PERSON_QR"), deps.policy, Draft())
    seller, invite = deps.new_token(), deps.new_token()
    deps.store.create(deal, _token_hash(seller), _token_hash(invite))
    proposed = apply(deps.store, deal.id, Propose(), "SELLER", now)
    if not isinstance(proposed, Applied):
        return _outcome(proposed, "SELLER")
    return _resp(201, {"dealId": deal.id, "sellerToken": seller, "invite": invite, **view(proposed.deal, "SELLER")})


def _join(deal: Deal, body: dict[str, Any]) -> dict[str, Any]:
    deps = wiring.get()
    buyer = deps.new_token()
    if not deps.store.redeem_invite(deal.id, _token_hash(str(body.get("invite", ""))), _token_hash(buyer)):
        detail = "this invite was already redeemed or is wrong. Do not pay anything for this deal; ask for a new one"
        return _resp(409, {"error": "INVITE_USED", "detail": detail})
    return _resp(201, {"buyerToken": buyer, **view(deal, "BUYER")})


def _outcome(result: object, viewer: Party) -> dict[str, Any]:
    match result:
        case Applied():
            return _resp(200, view(result.deal, viewer))
        case NoOp():
            return _resp(200, {"noop": result.why})
        case Rejected():
            return _resp(409, {"error": result.code, "detail": result.detail})
        case NotFound():
            return _resp(404, {"error": "deal not found"})
        case _:
            raise TypeError(type(result).__name__)


_ACTION = re.compile(r"^/deals/([0-9a-f]{32})(?:/(join|sign|handover-pass|handover))?$")


def handler(event: dict[str, Any], _context: object = None) -> dict[str, Any]:
    deps = wiring.get()
    method, path = event["requestContext"]["http"]["method"], event["rawPath"]
    try:
        body: dict[str, Any] = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return _resp(400, {"error": "body is not JSON"})
    if method == "POST" and path == "/deals":
        return _create(body)
    m = _ACTION.match(path)
    if m is None:
        return _resp(404, {"error": "no such route"})
    deal_id, action = m.group(1), m.group(2)
    loaded = deps.store.load(deal_id)
    if loaded is None:
        return _resp(404, {"error": "deal not found"})
    deal, tokens = loaded
    auth = event.get("headers", {}).get("authorization", "")
    party = tokens.get(_token_hash(auth.removeprefix("Bearer ")))
    if method == "GET" and action is None:
        return _resp(200, view(deal, party))
    if method == "POST" and action == "join":
        return _join(deal, body)
    if method != "POST" or party is None:
        return _resp(401, {"error": "send the party token as Authorization: Bearer <token>"})
    inp: DealInput
    extra: dict[str, Any] = {}
    if action == "sign":
        inp = Sign(str(body.get("termsHash", "")))
    elif action == "handover-pass":
        pass_token = deps.new_token()
        inp, extra = IssueHandoverPass(pass_hash(pass_token)), {"pass": pass_token}
    else:
        inp = ConfirmHandover(str(body.get("pass", "")))
    result = apply(deps.store, deal_id, inp, party, deps.now_ms())
    response = _outcome(result, party)
    if isinstance(result, Applied) and extra:
        response["body"] = json.dumps({**json.loads(response["body"]), **extra})
    return response
