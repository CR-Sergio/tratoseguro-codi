"""transition(deal, input, ctx): pure, total, deterministic. Never raises for any state and input.

Every match lists every variant. A new state or input breaks pyright (reportMatchNotExhaustive)
until each function decides what to do with it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import assert_never

from trato.domain import ledger
from trato.domain.model import (
    AwaitingFunds,
    Cancel,
    Cancelled,
    Changed,
    ChargeIssued,
    ChargeSettled,
    Closed,
    ConfirmHandover,
    Ctx,
    Deal,
    DealInput,
    Draft,
    Effect,
    Expired,
    FundedInPerson,
    IndexCharge,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    Notify,
    PartiallySigned,
    Party,
    PayoutConfirmed,
    PayoutLeg,
    Propose,
    Proposed,
    Rejected,
    RequestCodiCharge,
    RequestPayout,
    ScheduleTimer,
    Settlement,
    SettlementReason,
    Settling,
    Sign,
    Signature,
    TimerFired,
    Transition,
)
from trato.domain.money import ZERO, Mxn

_Refunding = FundedInPerson | Settling | Closed | Expired | Cancelled


def terms_hash(deal: Deal) -> str:
    t = deal.terms
    terms: dict[str, object] = {"deal": deal.id, "title": t.title, "amount": t.amount.centavos, "delivery": t.delivery}
    if t.photos:  # only when present, so the hash of every deal without photos is unchanged
        terms["photos"] = list(t.photos)
    canonical = json.dumps(terms, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def pass_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def transition(deal: Deal, inp: DealInput, ctx: Ctx) -> Transition:
    s = deal.state
    match s:
        case Draft():
            return _draft(deal, inp, ctx)
        case Proposed() | PartiallySigned():
            return _proposed(deal, s, inp, ctx)
        case AwaitingFunds():
            return _awaiting_funds(deal, s, inp, ctx)
        case FundedInPerson():
            return _funded_in_person(deal, s, inp, ctx)
        case Settling():
            return _settling(deal, s, inp, ctx)
        case Closed() | Expired():
            return _terminal(deal, s, inp)
        case Cancelled():
            return _cancelled(deal, s, inp)
        case _:
            assert_never(s)


def _other(party: Party) -> Party:
    return "SELLER" if party == "BUYER" else "BUYER"


def _reject(state: object, inp: object) -> Rejected:
    return Rejected("NOT_ACCEPTED_IN_STATE", f"{type(state).__name__} does not accept {type(inp).__name__}")


def _late_leg(deal: Deal, transaction_id: str, amount: Mxn) -> PayoutLeg:
    """The id is per pey transaction, so a retried fact or payout can never pay the same money twice."""
    return PayoutLeg(f"{deal.id}:LATE:{transaction_id}", "BUYER", amount)


def _late_funds(deal: Deal, s: _Refunding, inp: ChargeSettled) -> Transition:
    """Money that reaches a deal that can no longer use it: the ledger owns it until the refund leg is paid."""
    if inp.transaction_id in s.credited:
        return NoOp("DUPLICATE_FACT")
    if inp.amount <= ZERO:
        return Rejected("UNKNOWN_CHARGE", f"payment {inp.transaction_id} has no positive amount")
    post = LedgerPost(ledger.post("LATE_FUNDS", ledger.CLEARING, [(ledger.late_funds(deal.id), inp.amount)]))
    leg = _late_leg(deal, inp.transaction_id, inp.amount)
    return Changed(
        replace(s, credited=(*s.credited, inp.transaction_id), refunding=(*s.refunding, leg)),
        "LateFundsRecorded",
        (post, RequestPayout(leg), Notify("BUYER", "LATE_FUNDS")),
    )


def _late_refund_paid(deal: Deal, s: _Refunding, inp: PayoutConfirmed) -> Transition:
    leg = next((leg for leg in s.refunding if leg.payout_id == inp.payout_id), None)
    if leg is None:
        return NoOp("DUPLICATE_FACT")
    post = LedgerPost(ledger.post("LATE_REFUND", ledger.late_funds(deal.id), [(ledger.CLEARING, leg.amount)]))
    refunding = tuple(p for p in s.refunding if p.payout_id != inp.payout_id)
    return Changed(replace(s, refunding=refunding), "LateRefundPaid", (post,))


def _draft(deal: Deal, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case Propose():
            if ctx.actor != "SELLER":
                return Rejected("WRONG_ACTOR", "only the seller proposes")
            if deal.terms.amount > deal.policy.max_amount or deal.terms.amount <= ZERO:
                return Rejected("AMOUNT_OVER_LIMIT", "amount must be above 0 and within the policy limit")
            expires = ctx.now + deal.policy.proposal_ttl_ms
            return Changed(
                Proposed(terms_hash(deal), expires),
                "Proposed",
                (ScheduleTimer("PROPOSAL", expires), Notify("BUYER", "PROPOSED")),
            )
        case TimerFired():
            return NoOp("STALE_TIMER")
        case (
            Sign()
            | Cancel()
            | ChargeIssued()
            | ChargeSettled()
            | IssueHandoverPass()
            | ConfirmHandover()
            | PayoutConfirmed()
        ):
            return _reject(deal.state, inp)
        case _:
            assert_never(inp)


def _proposed(deal: Deal, s: Proposed | PartiallySigned, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case Sign():
            if ctx.actor == "SYSTEM":
                return Rejected("WRONG_ACTOR", "only a party signs")
            if inp.terms_hash != s.terms_hash:
                return Rejected("TERMS_CHANGED", "the signature is over different terms")
            sig = Signature(ctx.actor, s.terms_hash, ctx.now)
            match s:
                case Proposed():
                    return Changed(PartiallySigned(s.terms_hash, s.expires_at, sig), "Signed", ())
                case PartiallySigned():
                    if s.first.party == ctx.actor:
                        return NoOp("DUPLICATE_FACT")
                    return _start_funding(deal, s, sig, ctx)
                case _:
                    assert_never(s)
        case TimerFired():
            if inp.timer != "PROPOSAL" or ctx.now < s.expires_at:
                return NoOp("STALE_TIMER")
            return Changed(Expired(ctx.now, ()), "ProposalExpired", (Notify("SELLER", "EXPIRED"),))
        case Cancel():
            if ctx.actor == "SYSTEM":
                return Rejected("WRONG_ACTOR", "only a party cancels")
            return Changed(Cancelled(ctx.now, ctx.actor), "Cancelled", (Notify(_other(ctx.actor), "CANCELLED"),))
        case Propose() | ChargeIssued() | ChargeSettled() | IssueHandoverPass() | ConfirmHandover() | PayoutConfirmed():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _start_funding(deal: Deal, s: PartiallySigned, second: Signature, ctx: Ctx) -> Changed:
    deadline = ctx.now + deal.policy.funding_ttl_ms
    amount = deal.terms.amount
    return Changed(
        AwaitingFunds(s.terms_hash, (s.first, second), amount, ZERO, deadline, None, ()),
        "BothSigned",
        (
            RequestCodiCharge(amount, f"TratoSeguro {deal.id[:8]}", deal.policy.qr_expiration_s),
            ScheduleTimer("FUNDING", deadline),
            Notify("BUYER", "FUNDING_REQUESTED"),
        ),
    )


def _awaiting_funds(deal: Deal, s: AwaitingFunds, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case ChargeIssued():
            if s.charge is not None:
                return NoOp("DUPLICATE_FACT")
            return Changed(
                replace(s, charge=inp.charge),
                "ChargeIssued",
                (IndexCharge(inp.charge.qr_id, inp.qr_image),),
            )
        case ChargeSettled():
            if inp.transaction_id in s.credited:
                return NoOp("DUPLICATE_FACT")
            if s.charge is None or inp.qr_id != s.charge.qr_id or inp.amount <= ZERO:
                return Rejected("UNKNOWN_CHARGE", f"QR {inp.qr_id} is not this deal's charge")
            credited = (*s.credited, inp.transaction_id)
            to_hold = min(inp.amount, s.due - s.received)  # the hold never holds more than the deal amount
            excess = inp.amount - to_hold
            post = LedgerPost(ledger.post("FUNDING", ledger.CLEARING, [(ledger.hold(deal.id), to_hold)]))
            if s.received + to_hold < s.due:
                return Changed(replace(s, received=s.received + to_hold, credited=credited), "PartiallyFunded", (post,))
            meetup = ctx.now + deal.policy.meetup_ttl_ms
            overpaid: tuple[Effect, ...] = ()
            refunding: tuple[PayoutLeg, ...] = ()
            if excess > ZERO:
                late = ledger.post("LATE_FUNDS", ledger.CLEARING, [(ledger.late_funds(deal.id), excess)])
                leg = _late_leg(deal, inp.transaction_id, excess)
                refunding = (leg,)
                overpaid = (LedgerPost(late), RequestPayout(leg), Notify("BUYER", "LATE_FUNDS"))
            return Changed(
                FundedInPerson(s.due, meetup, None, credited, refunding),
                "Funded",
                (
                    post,
                    *overpaid,
                    ScheduleTimer("MEETUP", meetup),
                    Notify("BUYER", "FUNDED"),
                    Notify("SELLER", "FUNDED"),
                ),
            )
        case TimerFired():
            if inp.timer != "FUNDING" or ctx.now < s.funding_deadline:
                return NoOp("STALE_TIMER")
            if s.received == ZERO:
                return Changed(Expired(ctx.now, ()), "FundingExpired", (Notify("BUYER", "EXPIRED"),))
            return _settle(deal, s.received, ZERO, s.received, "FUNDING_LAPSED_PARTIAL", s.credited, ())
        case Cancel():
            if ctx.actor == "SYSTEM":
                return Rejected("WRONG_ACTOR", "only a party cancels")
            if s.received != ZERO:
                return Rejected("HAS_FUNDS", "money is already held for this deal; it ends by its funding deadline")
            return Changed(
                Cancelled(ctx.now, ctx.actor, s.credited),
                "Cancelled",
                (Notify(_other(ctx.actor), "CANCELLED"),),
            )
        case Propose() | Sign() | IssueHandoverPass() | ConfirmHandover() | PayoutConfirmed():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _funded_in_person(deal: Deal, s: FundedInPerson, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case IssueHandoverPass():
            if ctx.actor != "BUYER":
                return Rejected("WRONG_ACTOR", "only the buyer holds the handover pass")
            return Changed(replace(s, pass_hash=inp.token_hash), "PassIssued", ())
        case ConfirmHandover():
            if ctx.actor != "SELLER":
                return Rejected("WRONG_ACTOR", "the seller scans the buyer's pass")
            if s.pass_hash is None:
                return Rejected("NO_HANDOVER_PASS", "the buyer has not issued a pass yet")
            if pass_hash(inp.token) != s.pass_hash:
                return Rejected("BAD_HANDOVER_PASS", "the pass does not match")
            return _settle(deal, s.funded, s.funded, ZERO, "HANDOVER_CONFIRMED", s.credited, s.refunding)
        case ChargeSettled():
            return _late_funds(deal, s, inp)
        case TimerFired():
            if inp.timer != "MEETUP" or ctx.now < s.meetup_deadline:
                return NoOp("STALE_TIMER")
            return _settle(deal, s.funded, ZERO, s.funded, "MEETUP_DEADLINE_MISSED", s.credited, s.refunding)
        case PayoutConfirmed():
            return _late_refund_paid(deal, s, inp)
        case Propose() | Sign() | Cancel() | ChargeIssued():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _settle(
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


def _settling(deal: Deal, s: Settling, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case PayoutConfirmed():
            leg = next((leg for leg in s.pending if leg.payout_id == inp.payout_id), None)
            if leg is None:
                return _late_refund_paid(deal, s, inp)
            post = LedgerPost(ledger.post("PAYOUT", ledger.payable(deal.id, leg.to), [(ledger.CLEARING, leg.amount)]))
            pending = tuple(p for p in s.pending if p.payout_id != inp.payout_id)
            if pending:
                return Changed(replace(s, pending=pending), "PayoutConfirmed", (post,))
            return Changed(Closed(s.settlement, ctx.now, s.credited, s.refunding), "Closed", (post,))
        case ChargeSettled():
            return _late_funds(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case Cancel():
            return _reject(s, inp)
        case Propose() | Sign() | ChargeIssued() | IssueHandoverPass() | ConfirmHandover():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _terminal(deal: Deal, s: Closed | Expired, inp: DealInput) -> Transition:
    match inp:
        case ChargeSettled():
            return _late_funds(deal, s, inp)
        case PayoutConfirmed():
            return _late_refund_paid(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case Propose() | Sign() | Cancel() | ChargeIssued() | IssueHandoverPass() | ConfirmHandover():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _cancelled(deal: Deal, s: Cancelled, inp: DealInput) -> Transition:
    match inp:
        case ChargeSettled():
            return _late_funds(deal, s, inp)
        case PayoutConfirmed():
            return _late_refund_paid(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case Propose() | Sign() | Cancel() | ChargeIssued() | IssueHandoverPass() | ConfirmHandover():
            return _reject(s, inp)
        case _:
            assert_never(inp)
