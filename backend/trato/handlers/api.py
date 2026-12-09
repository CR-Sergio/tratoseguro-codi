"""HTTP API (API Gateway v2 payload). Parties act through capability tokens. Creating a deal returns the
seller's token and a one-time buyer invite; the buyer's token is minted only when the invite is
redeemed (`POST /deals/<id>/join`), once. The CoDi charge is shown only to the buyer token, so money
enters a deal only from whoever redeemed the invite: if the seller redeems it himself, the only payer
left is the seller. Tokens are capabilities, not identities. Bodies are parsed here, at the boundary."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import logging
import re
from typing import Any, cast

from trato.adapters.accounts import AccountConflict
from trato.adapters.store import VersionConflict
from trato.domain.edges import public_status
from trato.domain.ledger import balances
from trato.domain.model import (
    AwaitingFunds,
    Cancel,
    Cancelled,
    Closed,
    ConfirmHandover,
    Deal,
    DealInput,
    Draft,
    Expired,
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
from trato.domain.transition import pass_hash, terms_hash
from trato.handlers import accounts_routes, disputes, mediation, wiring
from trato.handlers.accounts_routes import header, resp, session_account
from trato.ports import PhotoUnknown
from trato.reputation import counterpart
from trato.service import Applied, NotFound, apply

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "Prototipo académico. No capta ni custodia recursos del público; las pruebas usan montos simbólicos "
    "en cuentas propias del equipo; una operación real requeriría un socio autorizado conforme a la Ley Fintech."
)


MAX_TITLE = 80
MAX_PHOTOS, MAX_PHOTO_BYTES = 6, 1_500_000
PHOTOS_PER_IP, PHOTO_WINDOW_S = 30, 3600
_JPEG = b"\xff\xd8\xff"
_SURROGATE = re.compile("[\ud800-\udfff]")
_SHA256 = re.compile(r"[0-9a-f]{64}")

_resp = resp
_SESSION_INVALID = resp(401, {"error": "SESSION_INVALID", "detail": "your session ended; sign in again"})


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def viewer(deal_parties: dict[str, Party], deal_accounts: dict[str, Party], headers: dict[str, str]) -> Party | None:
    """The one place that decides who is asking: the capability token wins, else the signed-in account
    that is linked to this deal. `view` only renders for whatever this returns."""
    bearer = header(headers, "authorization")
    party = deal_parties.get(_token_hash(bearer.removeprefix("Bearer ")))
    if party is not None:
        return party
    account_id = session_account(headers)
    return None if account_id is None else deal_accounts.get(account_id)


def _link(account_id: str, deal: Deal, role: Party) -> bool:
    """Best effort: callers run it after the deal or the invite is committed, so a failure here must never
    cost the party its token. The token still works; the deal can be claimed later."""
    deps = wiring.get()
    try:
        deps.accounts.link(
            account_id, deal.id, role, deal.terms.title, to_decimal_string(deal.terms.amount), deps.now_ms()
        )
    except AccountConflict:
        return False
    except Exception:
        logger.exception("linking %s to deal %s failed", role, deal.id)
        return False
    return True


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
    if viewer is not None:
        record = counterpart(deps.store, deps.accounts, deal.id, viewer)
        if record is not None:
            out["counterpart"] = record
    if viewer is not None:  # the URLs are for the deal's parties only; the hashes alone are in termsHash
        out["photos"] = [{"sha256": sha, "url": deps.photos.url(sha)} for sha in deal.terms.photos]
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
    if isinstance(s, Cancelled):
        out["cancelledBy"], out["cancelledAt"] = s.by, s.at
    if isinstance(s, FundedInPerson):
        out["deadline"], out["passIssued"] = s.meetup_deadline, s.pass_hash is not None
    if isinstance(s, Settling | Closed):
        st = s.settlement
        settlement: dict[str, Any] = {
            "toSeller": to_decimal_string(st.to_seller),
            "toBuyer": to_decimal_string(st.to_buyer),
            "reason": st.reason,
        }
        out["settlement"] = settlement
        if st.ruling is not None and viewer is not None:
            settlement["ruling"] = disputes.ruling_json(st.ruling.outcome, st.ruling.note, st.ruling.at)
    if viewer is not None and (dispute := disputes.case(deal, viewer)) is not None:
        out["dispute"] = dispute
    if isinstance(s, Settling):
        out["release"] = "SIMULATED (modelo C)"
    if viewer is not None and isinstance(s, Closed | Expired):
        out["receipt"] = _receipt(deal, s)
    return out


LATE_EVENTS = ("LateFundsRecorded", "LateRefundPaid")  # after the end: they never say how the deal ended


def _receipt(deal: Deal, s: Closed | Expired) -> dict[str, Any]:
    """The closing record, for the deal's parties only: who signed and when, what was paid and when, how it
    ended. Only times, amounts and reasons: never tokens, account ids or pey identifiers."""
    log = wiring.get().store.event_log(deal.id)
    signatures = [{"party": actor, "at": at} for event, actor, at in log if event in ("Signed", "BothSigned")]
    receipt: dict[str, Any] = {"termsHash": terms_hash(deal), "signatures": signatures, "paid": None}
    funding = [at for event, _, at in log if event in ("PartiallyFunded", "Funded")]
    match s:
        case Closed():
            st = s.settlement
            receipt["paid"] = {"amount": to_decimal_string(st.to_seller + st.to_buyer + st.fee), "at": funding[-1]}
            receipt["settlement"] = {
                "toSeller": to_decimal_string(st.to_seller),
                "toBuyer": to_decimal_string(st.to_buyer),
                "fee": to_decimal_string(st.fee),
                "reason": st.reason,
            }
            receipt["closedAt"] = s.closed_at
            if (section := disputes.receipt_section(deal, s)) is not None:
                receipt["dispute"] = section
        case Expired():
            receipt["endedBy"] = next(e for e, _, _ in reversed(log) if e not in LATE_EVENTS)
            receipt["closedAt"] = s.at
    return receipt


def _create(body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    deps = wiring.get()
    account_id = session_account(headers)
    if account_id is None and header(headers, "x-trato-session"):
        return _SESSION_INVALID
    try:
        amount = parse_mxn(str(body["amount"]))
    except (KeyError, MoneyError) as e:
        return _resp(400, {"error": f"bad request: {e}"})
    if amount.centavos <= 0:
        return _resp(400, {"error": "AMOUNT_INVALID", "detail": "amount: more than zero"})
    raw_title = body.get("title")
    title = raw_title.strip() if isinstance(raw_title, str) else ""
    if not title or len(title) > MAX_TITLE:
        return _resp(400, {"error": "TITLE_INVALID", "detail": f"title: a text of 1 to {MAX_TITLE} characters"})
    photos = body.get("photos", [])
    if (
        not isinstance(photos, list)
        or len(photos) > MAX_PHOTOS
        or not all(isinstance(p, str) and _SHA256.fullmatch(p) for p in photos)
        or len(set(photos)) != len(photos)
    ):
        return _resp(400, {"error": "PHOTO_INVALID", "detail": f"photos: up to {MAX_PHOTOS} distinct sha256 values"})
    try:
        deps.photos.seal(tuple(photos))
    except PhotoUnknown:
        return _resp(400, {"error": "PHOTO_UNKNOWN", "detail": "one of the photos was never uploaded; upload it again"})
    now = deps.now_ms()
    terms = Terms(title, amount, "IN_PERSON_QR", tuple(photos))
    deal = Deal(deps.new_id(), 0, now, terms, deps.policy, Draft())
    seller, invite = deps.new_token(), deps.new_token()
    deps.store.create(deal, _token_hash(seller), _token_hash(invite))
    deps.photos.release(tuple(photos))
    proposed = apply(deps.store, deal.id, Propose(), "SELLER", now)
    if isinstance(proposed, Rejected) and proposed.code == "AMOUNT_OVER_LIMIT":
        limit = to_decimal_string(deal.policy.max_amount)
        return _resp(409, {"error": proposed.code, "detail": proposed.detail, "maxAmount": limit})
    if not isinstance(proposed, Applied):
        return _outcome(proposed, "SELLER")
    linked = account_id is not None and _link(account_id, proposed.deal, "SELLER")
    return _resp(
        201,
        {"dealId": deal.id, "sellerToken": seller, "invite": invite, "linked": linked, **view(proposed.deal, "SELLER")},
    )


def _upload_photo(body: dict[str, Any], ip: str) -> dict[str, Any]:
    """Anyone may upload, within the IP limit; a photo is only readable once a deal names it. The server decides
    what the bytes are and what their hash is."""
    deps = wiring.get()
    if not deps.email.take("photo-ip", ip or "unknown", PHOTOS_PER_IP, PHOTO_WINDOW_S, deps.now_ms() // 1000):
        return resp(429, {"error": "RATE_LIMITED", "detail": "Demasiadas fotos. Espera un rato e inténtalo de nuevo."})
    raw = body.get("data")
    if not isinstance(raw, str):
        return _resp(400, {"error": "PHOTO_INVALID", "detail": "data must be a base64 JPEG"})
    if len(raw) > MAX_PHOTO_BYTES * 4 // 3 + 8:
        return _resp(413, {"error": "PHOTO_TOO_BIG", "detail": "the photo is over 1.5 MB"})
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        return _resp(400, {"error": "PHOTO_INVALID", "detail": "data is not base64"})
    if len(data) > MAX_PHOTO_BYTES:
        return _resp(413, {"error": "PHOTO_TOO_BIG", "detail": "the photo is over 1.5 MB"})
    if not data.startswith(_JPEG):
        return _resp(400, {"error": "PHOTO_INVALID", "detail": "only JPEG photos"})
    return _resp(201, {"sha256": deps.photos.put_pending(data)})


def _join(deal: Deal, body: dict[str, Any], headers: dict[str, str], party: Party | None) -> dict[str, Any]:
    deps = wiring.get()
    if isinstance(deal.state, Cancelled):
        return _resp(409, {"error": "CANCELLED", "detail": "this deal was cancelled; nobody pays anything for it"})
    if party == "SELLER":  # the seller's own token or account: opening their own invite must not spend it
        return _resp(403, {"error": "OWN_DEAL", "detail": "you sell this deal; the invite is for the buyer"})
    account_id = session_account(headers)
    if account_id is None and header(headers, "x-trato-session"):
        return _SESSION_INVALID
    buyer = deps.new_token()
    if not deps.store.redeem_invite(deal.id, _token_hash(str(body.get("invite", ""))), _token_hash(buyer)):
        detail = "this invite was already redeemed or is wrong. Do not pay anything for this deal; ask for a new one"
        return _resp(409, {"error": "INVITE_USED", "detail": detail})
    # Redeeming does not look at the state, so a cancel can land between the load above and the redeem.
    current = deps.store.load(deal.id)
    if current is None or isinstance(current[0].state, Cancelled):
        return _resp(409, {"error": "CANCELLED", "detail": "this deal was cancelled; nobody pays anything for it"})
    deal = current[0]
    accounts_routes.resurface(deal.id)
    linked = False
    if account_id is not None and account_id not in deps.store.load_accounts(deal.id):
        linked = _link(account_id, deal, "BUYER")  # a seller joining their own deal keeps just the token
    return _resp(201, {"buyerToken": buyer, "linked": linked, **view(deal, "BUYER")})


def _claim(body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    """Tie a deal this browser already holds a token for to the signed-in account, once."""
    deps = wiring.get()
    account_id = session_account(headers)
    if account_id is None:
        return _SESSION_INVALID
    deal_id = str(body.get("dealId", ""))
    loaded = deps.store.load(deal_id) if re.fullmatch(r"[0-9a-f]{32}", deal_id) else None
    party = None if loaded is None else loaded[1].get(_token_hash(str(body.get("token", ""))))
    if loaded is None or party is None:
        return _resp(403, {"error": "BAD_TOKEN", "detail": "that deal or token is not valid"})
    if deps.store.load_accounts(deal_id).get(account_id) == party:
        return _resp(200, {"deal": view(loaded[0], party)})
    if not _link(account_id, loaded[0], party):
        return _resp(409, {"error": "ALREADY_LINKED", "detail": "this part of the deal belongs to another account"})
    return _resp(200, {"deal": view(loaded[0], party)})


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


_ACTION = re.compile(r"^/deals/([0-9a-f]{32})(?:/(join|sign|cancel|handover-pass|handover|dispute|evidence))?$")


def _has_lone_surrogate(value: object) -> bool:
    """A lone UTF-16 surrogate is valid JSON text but cannot be encoded as UTF-8, so no string may keep one."""
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if _SURROGATE.search(item):
                return True
        elif isinstance(item, list):
            stack.extend(cast("list[object]", item))
        elif isinstance(item, dict):
            for k, v in cast("dict[object, object]", item).items():
                stack.extend((k, v))
    return False


def handler(event: dict[str, Any], _context: object = None) -> dict[str, Any]:
    try:
        return _route(event)
    except VersionConflict:  # lost every retry to concurrent writers: the client refreshes (web/api.js treats 409)
        return _resp(409, {"error": "VERSION_CONFLICT", "detail": "the deal changed while you acted; try again"})


def _route(event: dict[str, Any]) -> dict[str, Any]:
    deps = wiring.get()
    method, path = event["requestContext"]["http"]["method"], event["rawPath"]
    try:
        parsed = json.loads(event.get("body") or "{}")
    except (ValueError, RecursionError):  # bad JSON, or an integer literal over 4300 digits
        return _resp(400, {"error": "body is not JSON"})
    if not isinstance(parsed, dict):
        return _resp(400, {"error": "body must be a JSON object"})
    if _has_lone_surrogate(parsed):
        return _resp(400, {"error": "body is not valid text"})
    body: dict[str, Any] = parsed
    headers: dict[str, str] = event.get("headers") or {}
    ip = str(event["requestContext"]["http"].get("sourceIp", ""))
    if method == "POST" and path == "/me/deals/claim":
        return _claim(body, headers)
    if path.startswith("/auth/") or path == "/me" or path.startswith("/me/"):
        query = event.get("queryStringParameters") or {}
        return accounts_routes.handle(method, path, body, headers, ip, query) or _resp(404, {"error": "no such route"})
    if method == "POST" and path == "/photos":
        return _upload_photo(body, ip)
    if method == "POST" and path == "/deals":
        return _create(body, headers)
    m = _ACTION.match(path)
    if m is None:
        return mediation.handle(method, path, body, headers)
    deal_id, action = m.group(1), m.group(2)
    loaded = deps.store.load(deal_id)
    if loaded is None:
        return _resp(404, {"error": "deal not found"})
    deal, tokens = loaded
    party = viewer(tokens, deps.store.load_accounts(deal_id) if header(headers, "x-trato-session") else {}, headers)
    if method == "GET" and action is None:
        return _resp(200, view(deal, party))
    if method == "POST" and action == "join":
        return _join(deal, body, headers, party)
    if method != "POST" or party is None:
        return _resp(401, {"error": "send the party token as Authorization: Bearer <token>"})
    if action in ("dispute", "evidence"):
        submitted = disputes.submit(deal_id, action, body, party)
        return submitted if isinstance(submitted, dict) else _outcome(submitted, party)
    inp: DealInput
    extra: dict[str, Any] = {}
    if action == "sign":
        inp = Sign(str(body.get("termsHash", "")))
    elif action == "cancel":
        inp = Cancel()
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
