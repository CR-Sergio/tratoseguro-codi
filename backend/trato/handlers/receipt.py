"""The closing receipt: who signed and when, what was paid and when, how the deal ended. Only times, amounts,
reasons and what each party typed: never tokens, account ids, IPs, user agents or pey identifiers.
The text itself is `view.contract`, so both parties read one receipt."""

from __future__ import annotations

from typing import Any

from trato.domain.model import Closed, Deal, Expired
from trato.domain.money import format_mxn, to_decimal_string
from trato.domain.transition import terms_hash
from trato.handlers import contracts, disputes, wiring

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


_ENDED = {
    "HANDOVER_CONFIRMED": "Se confirmó la entrega y el dinero fue a quien vende.",
    "FUNDING_LAPSED_PARTIAL": "El pago no se completó a tiempo y el dinero regresó a quien compra.",
    "MEETUP_DEADLINE_MISSED": "No se vieron a tiempo y el dinero regresó completo a quien compra.",
    "DISPUTE_RULING": "El equipo decidió el caso.",
    "DISPUTE_LAPSED": "Nadie decidió a tiempo y el dinero regresó a quien compra.",
}
_SIDE = {"SELLER": "Quien vende", "BUYER": "Quien compra"}


def mail_text(deal: Deal) -> str:
    """The receipt as plain text for the closing mail: the signed text, the hash, who signed, the payment, the end.
    It reads the stored contract, so it says what the parties signed, whatever the templates say today."""
    if not isinstance(deal.state, Closed):
        return ""
    r = receipt(deal, deal.state)
    shown = contracts.contract_view(deal)
    head = f"Contrato de {shown['label']}, versión {shown['version']}" if shown["sealed"] else shown["note"]
    lines = [head]
    if shown["summary"]:
        lines.append(shown["summary"])
    lines += [f"{n}. {clause}" for n, clause in enumerate(shown["clauses"], 1)]
    lines += ["", f"Huella: {r['termsHash']}", "Firmas:"]
    for sig in r["signatures"]:
        who = f"{_SIDE[sig['party']]}: {sig.get('name') or 'sin nombre'}, {contracts.stamp(sig['at'])}"
        lines.append(who + (", marcó «Leí el trato y estoy de acuerdo»" if sig.get("agreed") else ""))
    if r["paid"] is not None:
        st = deal.state.settlement
        lines.append(f"Pago: {format_mxn(st.to_seller + st.to_buyer + st.fee)} el {contracts.stamp(r['paid']['at'])}")
    lines.append(_ENDED[r["settlement"]["reason"]])
    return "\n".join(lines)
