"""The closing receipt: who signed and when, what was paid and when, how the deal ended. Only times, amounts,
reasons and what each party typed: never tokens, account ids, IPs, user agents or pey identifiers.
The text itself is `view.contract`, so both parties read one receipt."""

from __future__ import annotations

from typing import Any

from trato.domain.model import Closed, Deal, Expired
from trato.domain.money import to_decimal_string
from trato.domain.transition import terms_hash
from trato.handlers import disputes, wiring

LATE_EVENTS = ("LateFundsRecorded", "LateRefundPaid")  # after the end: they never say how the deal ended


def receipt(deal: Deal, s: Closed | Expired) -> dict[str, Any]:
    store = wiring.get().store
    log = store.event_log(deal.id)
    evidence = {str(party): item for party, item in store.signatures(deal.id).items()}
    signatures: list[dict[str, Any]] = []
    for event, actor, at in log:
        if event not in ("Signed", "BothSigned"):
            continue
        entry: dict[str, Any] = {"party": actor, "at": at}
        if (item := evidence.get(actor)) is not None:
            entry |= {
                "name": item["name"],
                "agreed": item["agreed"],
                "template": item["template"],
                "version": int(item["version"]),
            }
        signatures.append(entry)
    out: dict[str, Any] = {"termsHash": terms_hash(deal), "signatures": signatures, "paid": None}
    funding = [at for event, _, at in log if event in ("PartiallyFunded", "Funded")]
    match s:
        case Closed():
            st = s.settlement
            out["paid"] = {"amount": to_decimal_string(st.to_seller + st.to_buyer + st.fee), "at": funding[-1]}
            out["settlement"] = {
                "toSeller": to_decimal_string(st.to_seller),
                "toBuyer": to_decimal_string(st.to_buyer),
                "fee": to_decimal_string(st.fee),
                "reason": st.reason,
            }
            out["closedAt"] = s.closed_at
            if (section := disputes.receipt_section(deal, s)) is not None:
                out["dispute"] = section
        case Expired():
            out["endedBy"] = next(e for e, _, _ in reversed(log) if e not in LATE_EVENTS)
            out["closedAt"] = s.at
    return out
