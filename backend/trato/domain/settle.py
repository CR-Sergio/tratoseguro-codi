"""Shared by every transition module that moves money: settlements and late funds."""

from __future__ import annotations

from dataclasses import replace

from trato.domain import ledger
from trato.domain.model import (
    Cancelled,
    Changed,
    ChargeSettled,
    Closed,
    Deal,
    Effect,
    Expired,
    FundedInPerson,
    LedgerPost,
    NoOp,
    Notify,
    Party,
    PayoutConfirmed,
    PayoutLeg,
    Rejected,
    RequestPayout,
    Settlement,
    SettlementReason,
    Settling,
    Transition,
)
from trato.domain.money import ZERO, Mxn

Refunding = FundedInPerson | Settling | Closed | Expired | Cancelled


def late_leg(deal: Deal, transaction_id: str, amount: Mxn) -> PayoutLeg:
    """The id is per pey transaction, so a retried fact or payout can never pay the same money twice."""
    return PayoutLeg(f"{deal.id}:LATE:{transaction_id}", "BUYER", amount)


def late_funds(deal: Deal, s: Refunding, inp: ChargeSettled) -> Transition:
    """Money that reaches a deal that can no longer use it: the ledger owns it until the refund leg is paid."""
    if inp.transaction_id in s.credited:
        return NoOp("DUPLICATE_FACT")
    if inp.amount <= ZERO:
        return Rejected("UNKNOWN_CHARGE", f"payment {inp.transaction_id} has no positive amount")
    post = LedgerPost(ledger.post("LATE_FUNDS", ledger.CLEARING, [(ledger.late_funds(deal.id), inp.amount)]))
    leg = late_leg(deal, inp.transaction_id, inp.amount)
    return Changed(
        replace(s, credited=(*s.credited, inp.transaction_id), refunding=(*s.refunding, leg)),
        "LateFundsRecorded",
        (post, RequestPayout(leg), Notify("BUYER", "LATE_FUNDS")),
    )


def late_refund_paid(deal: Deal, s: Refunding, inp: PayoutConfirmed) -> Transition:
    leg = next((leg for leg in s.refunding if leg.payout_id == inp.payout_id), None)
    if leg is None:
        return NoOp("DUPLICATE_FACT")
    post = LedgerPost(ledger.post("LATE_REFUND", ledger.late_funds(deal.id), [(ledger.CLEARING, leg.amount)]))
    refunding = tuple(p for p in s.refunding if p.payout_id != inp.payout_id)
    return Changed(replace(s, refunding=refunding), "LateRefundPaid", (post,))


def settle(
    deal: Deal,
    funded: Mxn,
    to_seller: Mxn,
    to_buyer: Mxn,
    reason: SettlementReason,
    credited: tuple[str, ...],
    refunding: tuple[PayoutLeg, ...],
) -> Changed:
    settlement = Settlement(to_seller, to_buyer, funded - to_seller - to_buyer, reason)
    shares: tuple[tuple[Party, Mxn], ...] = (("SELLER", to_seller), ("BUYER", to_buyer))
    legs = tuple(PayoutLeg(f"{deal.id}:{reason}:{party}", party, amount) for party, amount in shares if amount != ZERO)
    post = ledger.post(
        reason,
        ledger.hold(deal.id),
        [(ledger.payable(deal.id, leg.to), leg.amount) for leg in legs] + [(ledger.FEE_REVENUE, settlement.fee)],
    )
    effects: tuple[Effect, ...] = (LedgerPost(post), *(RequestPayout(leg) for leg in legs))
    template = "RELEASED" if reason == "HANDOVER_CONFIRMED" else "REFUNDED"
    notify = (Notify("BUYER", template), Notify("SELLER", template))
    return Changed(Settling(settlement, legs, credited, refunding), "Settling", effects + notify)
