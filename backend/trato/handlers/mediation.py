"""The mediator routes of docs/design/disputes.md. Who may rule is decided here, before the domain sees a `Rule`:
a session of an account on the allowlist, a passkey proof in the same request, never a deal of the mediator's own,
and a limit per hour. The case view is built by `mediator_view` alone: it names no account, token or payment."""

from __future__ import annotations

import re
from typing import Any

from trato.config import key_fingerprint
from trato.domain.model import Closed, Deal, Disputed, NoOp, Rejected, Rule, Settling
from trato.domain.money import to_decimal_string
from trato.domain.transition import terms_hash
from trato.handlers import accounts_routes, wiring
from trato.handlers.accounts_routes import Proven, header, resp, session_account
from trato.service import Applied, NotFound, apply

RULINGS_PER_HOUR, RULING_WINDOW_S = 20, 3600
MAX_NOTE = 1000

_LIST = "/mediation/disputes"
_CASE = re.compile(r"^/mediation/disputes/([0-9a-f]{32})(/rule)?$")
_NO_SESSION = resp(401, {"error": "SESSION_INVALID", "detail": "send X-Trato-Session; sign in again"})
_NOT_MEDIATOR = resp(403, {"error": "NOT_MEDIATOR", "detail": "this account is not on the mediator list"})
_NO_CASE = resp(404, {"error": "DISPUTE_NOT_FOUND", "detail": "this deal has no dispute"})
_OWN_DEAL = resp(403, {"error": "OWN_DEAL", "detail": "you are part of this deal; another mediator must rule on it"})
_PASSKEY_REQUIRED = resp(
    403, {"error": "PASSKEY_REQUIRED", "detail": "Un fallo se confirma con tu huella o tu llave de acceso."}
)
_RATE_LIMITED = resp(429, {"error": "RATE_LIMITED", "detail": "Demasiados fallos en una hora. Espera un rato."})


def _photos(shas: tuple[str, ...]) -> list[dict[str, str]]:
    photos = wiring.get().photos
    return [{"sha256": sha, "url": photos.url(sha)} for sha in shas]


def mediator_view(deal: Deal) -> dict[str, Any]:
    """The case as the team sees it. The party view's rules do not apply here: this lists what a mediator may
    read and nothing else, so a field added to `view` for parties can never reach a mediator."""
    deps = wiring.get()
    s = deal.state
    out: dict[str, Any] = {
        "dealId": deal.id,
        "state": type(s).__name__,
        "title": deal.terms.title,
        "amount": to_decimal_string(deal.terms.amount),
        "termsHash": terms_hash(deal),
        "photos": _photos(deal.terms.photos),
        "events": [{"event": event, "by": actor, "at": at} for event, actor, at in deps.store.event_log(deal.id)],
        "entries": [
            {"by": e["by"], "at": e["at"], "statement": e["statement"], "photos": _photos(e["photos"])}
            for e in deps.store.case_file(deal.id)
        ],
    }
    if isinstance(s, Disputed):
        out["openedAt"], out["answerBy"], out["decideBy"] = s.opened_at, s.answer_by, s.decide_by
    if isinstance(s, Settling | Closed):
        st = s.settlement
        settlement: dict[str, Any] = {
            "toSeller": to_decimal_string(st.to_seller),
            "toBuyer": to_decimal_string(st.to_buyer),
            "reason": st.reason,
        }
        if st.ruling is not None:
            settlement["ruling"] = {"outcome": st.ruling.outcome, "note": st.ruling.note, "at": st.ruling.at}
        out["settlement"] = settlement
    return out


def _opened_at(deal_id: str) -> int | None:
    return next((at for event, _, at in wiring.get().store.event_log(deal_id) if event == "DisputeOpened"), None)


def _item(deal: Deal, opened_at: int) -> dict[str, Any]:
    deps, s = wiring.get(), deal.state
    answered = any(e["by"] == "BUYER" for e in deps.store.case_file(deal.id))
    item: dict[str, Any] = {
        "dealId": deal.id,
        "title": deal.terms.title,
        "amount": to_decimal_string(deal.terms.amount),
        "state": type(s).__name__,
        "openedAt": opened_at,
        "answerBy": None,
        "decideBy": None,
        "answered": answered,
        "ready": False,
    }
    if isinstance(s, Disputed):
        now = deps.now_ms()
        item["answerBy"], item["decideBy"] = s.answer_by, s.decide_by
        item["ready"] = now < s.decide_by and (answered or now >= s.answer_by)
    return item


def _list() -> dict[str, Any]:
    open_cases: list[dict[str, Any]] = []
    resolved: list[dict[str, Any]] = []
    deps = wiring.get()
    for deal_id in deps.store.disputes():  # newest first
        loaded = deps.store.load(deal_id)
        opened = _opened_at(deal_id)
        if loaded is None or opened is None:
            continue
        item = _item(loaded[0], opened)
        (open_cases if isinstance(loaded[0].state, Disputed) else resolved).append(item)
    open_cases.sort(key=lambda i: i["decideBy"])
    return resp(200, {"disputes": [*open_cases, *resolved]})


def _case(deal_id: str) -> Deal | None:
    """The deal, only when it has a dispute: a mediator reads no other deal."""
    loaded = wiring.get().store.load(deal_id)
    if loaded is None or _opened_at(deal_id) is None:
        return None
    return loaded[0]


def _read(deal_id: str) -> dict[str, Any]:
    deal = _case(deal_id)
    return _NO_CASE if deal is None else resp(200, mediator_view(deal))


def _rule(account_id: str, deal_id: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    deps = wiring.get()
    outcome, raw_note = body.get("outcome"), body.get("note")
    note = raw_note.strip() if isinstance(raw_note, str) else ""
    if outcome not in ("RELEASE", "REFUND"):
        return resp(400, {"error": "RULING_INVALID", "detail": "outcome: RELEASE or REFUND"})
    if not 1 <= len(note) <= MAX_NOTE:
        return resp(400, {"error": "NOTE_INVALID", "detail": f"note: a text of 1 to {MAX_NOTE} characters"})
    deal = _case(deal_id)
    if deal is None:
        return _NO_CASE
    if account_id in deps.store.load_accounts(deal_id):
        return _OWN_DEAL
    proof = body.get("proof")
    if isinstance(proof, dict) and "password" in proof:
        return _PASSKEY_REQUIRED
    account = deps.accounts.get(account_id)
    if account is None:
        return _NO_SESSION
    proven = accounts_routes._proof(account, header(headers, "x-trato-session"), body)
    if not isinstance(proven, Proven):
        return proven
    if proven.public_key is None:
        return _PASSKEY_REQUIRED
    # the pin is the key: the credential id is chosen by whoever registers it, so it is never compared
    if key_fingerprint(proven.public_key) not in deps.mediators.get(account_id, frozenset()):
        return _PASSKEY_REQUIRED
    # per clock hour: the window is the hour on the clock, not the last 60 minutes. Counted only after a pinned
    # passkey proved itself, so a thief with a session cannot burn the owner's budget.
    if not deps.email.take("ruling", account_id, RULINGS_PER_HOUR, RULING_WINDOW_S, deps.now_ms() // 1000):
        return _RATE_LIMITED
    result = apply(deps.store, deal_id, Rule(outcome, account_id, note), "MEDIATOR", deps.now_ms())
    match result:
        case Applied():
            return resp(200, mediator_view(result.deal))
        case Rejected():
            return resp(409, {"error": result.code, "detail": result.detail})
        case NoOp():
            return resp(200, {"noop": result.why})
        case NotFound():
            return _NO_CASE
        case _:
            raise TypeError(type(result).__name__)


def handle(method: str, path: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    """Any path api.py found no other route for: only /mediation/... is ours, the rest is a 404."""
    if not path.startswith("/mediation/"):
        return resp(404, {"error": "no such route"})
    account_id = session_account(headers)
    if account_id is None:
        return _NO_SESSION
    if account_id not in wiring.get().mediators:
        return _NOT_MEDIATOR
    if method == "GET" and path == _LIST:
        return _list()
    found = _CASE.match(path)
    if found is not None and method == "GET" and found.group(2) is None:
        return _read(found.group(1))
    if found is not None and method == "POST" and found.group(2) is not None:
        return _rule(account_id, found.group(1), body, headers)
    return resp(404, {"error": "no such route"})
