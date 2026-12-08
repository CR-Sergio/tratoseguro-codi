"""The party side of a dispute: the two routes, the case block of the deal view and the receipt section.
The mediator never appears here: a party sees what was said, when and how it ended, never who ruled."""

from __future__ import annotations

import re
from typing import Any

from trato.domain.dispute_model import Disputed
from trato.domain.model import AddEvidence, Closed, Deal, DealInput, OpenDispute, Party, Settling
from trato.handlers import wiring
from trato.handlers.accounts_routes import resp
from trato.ports import PhotoUnknown
from trato.service import Applied, apply

MAX_EVIDENCE_PHOTOS, MAX_STATEMENT = 4, 1000
_SHA256 = re.compile(r"[0-9a-f]{64}")
_ENDED = {"DISPUTE_RULING": "RULING", "DISPUTE_LAPSED": "LAPSED", "HANDOVER_CONFIRMED": "HANDOVER"}


def _bad(error: str, detail: str) -> dict[str, Any]:
    return resp(400, {"error": error, "detail": detail})


def submit(deal_id: str, action: str, body: dict[str, Any], party: Party) -> object:
    """The apply result for the transition, or a 400 response when the body or a photo is wrong."""
    deps = wiring.get()
    if action == "dispute" and not deps.mediators:
        return resp(409, {"error": "DISPUTES_OFF", "detail": "nobody can decide a dispute right now"})
    statement = body.get("statement")
    photos = body.get("photos", [])
    if not isinstance(statement, str) or not 1 <= len(statement.strip()) <= MAX_STATEMENT:
        return _bad("EVIDENCE_INVALID", f"statement: a text of 1 to {MAX_STATEMENT} characters")
    if (
        not isinstance(photos, list)
        or len(photos) > MAX_EVIDENCE_PHOTOS
        or not all(isinstance(p, str) and _SHA256.fullmatch(p) for p in photos)
        or len(set(photos)) != len(photos)
    ):
        return _bad("EVIDENCE_INVALID", f"photos: up to {MAX_EVIDENCE_PHOTOS} distinct sha256 values")
    hashes = tuple(photos)
    try:
        deps.photos.seal(hashes)
    except PhotoUnknown:
        return _bad("PHOTO_UNKNOWN", "one of the photos was never uploaded; upload it again")
    inp: DealInput = (OpenDispute if action == "dispute" else AddEvidence)(statement.strip(), hashes)
    result = apply(deps.store, deal_id, inp, party, deps.now_ms())
    if isinstance(result, Applied):
        deps.photos.release(hashes)
    return result


def case(deal: Deal, viewer: Party) -> dict[str, Any] | None:
    """The case file for a party; None when the deal never had a dispute."""
    deps = wiring.get()
    log = deps.store.event_log(deal.id)
    opened = next((at for event, _, at in log if event == "DisputeOpened"), None)
    if opened is None:
        return None
    entries = deps.store.case_file(deal.id)
    s = deal.state
    rules = deal.policy.disputes
    mine = sum(1 for e in entries if e["by"] == viewer)
    return {
        "openedAt": opened,
        "answerBy": s.answer_by if isinstance(s, Disputed) else None,
        "decideBy": s.decide_by if isinstance(s, Disputed) else None,
        "left": max(0, (rules.max_entries if rules else 0) - mine) if isinstance(s, Disputed) else 0,
        "entries": [
            {
                "by": e["by"],
                "at": e["at"],
                "statement": e["statement"],
                "photos": [{"sha256": sha, "url": deps.photos.url(sha)} for sha in e["photos"]],
            }
            for e in entries
        ],
    }


def receipt_section(deal: Deal, s: Settling | Closed) -> dict[str, Any] | None:
    deps = wiring.get()
    log = deps.store.event_log(deal.id)
    opened = next((at for event, _, at in log if event == "DisputeOpened"), None)
    if opened is None:
        return None
    entries = deps.store.case_file(deal.id)
    st = s.settlement
    section: dict[str, Any] = {
        "openedAt": opened,
        "entries": {side: sum(1 for e in entries if e["by"] == side) for side in ("SELLER", "BUYER")},
        "endedBy": _ENDED[st.reason],
    }
    if st.ruling is not None:
        section["ruling"] = ruling_json(st.ruling.outcome, st.ruling.note, st.ruling.at)
    return section


def ruling_json(outcome: str, note: str, at: int) -> dict[str, Any]:
    return {"outcome": outcome, "note": note, "at": at}
