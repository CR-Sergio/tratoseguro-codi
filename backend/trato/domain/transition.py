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
from trato.domain.contract_model import canonical
from trato.domain.model import (
    AddEvidence,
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
    Disputed,
    Draft,
    Effect,
    Expired,
    FundedInPerson,
    IndexCharge,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    Notify,
    OpenDispute,
    PartiallySigned,
    Party,
    PayoutConfirmed,
    PayoutLeg,
    Propose,
    Proposed,
    RecordSignature,
    Rejected,
    RequestCodiCharge,
    RequestPayout,
    Rule,
    ScheduleTimer,
    Settling,
    Sign,
    Signature,
    TimerFired,
    Transition,
)
from trato.domain.money import ZERO
from trato.domain.settle import late_funds, late_leg, late_refund_paid, pass_hash, settle
from trato.domain.transition_disputed import disputed, open_dispute


def terms_hash(deal: Deal) -> str:
    t = deal.terms
    terms: dict[str, object] = {"deal": deal.id, "title": t.title, "amount": t.amount.centavos, "delivery": t.delivery}
    if t.photos:  # only when present, so the hash of every deal without photos is unchanged
        terms["photos"] = list(t.photos)
    if t.contract is not None:  # only when present, so every deal proposed before contracts keeps its hash
        terms["contract"] = canonical(t.contract)
    sealed = json.dumps(terms, sort_keys=True)
    return hashlib.sha256(sealed.encode()).hexdigest()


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
        case Disputed():
            return disputed(deal, s, inp, ctx)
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
            | OpenDispute()
            | AddEvidence()
            | Rule()
        ):
            return _reject(deal.state, inp)
        case _:
            assert_never(inp)


def _proposed(deal: Deal, s: Proposed | PartiallySigned, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case Sign():
            if ctx.actor in ("SYSTEM", "MEDIATOR"):
                return Rejected("WRONG_ACTOR", "only a party signs")
            if inp.terms_hash != s.terms_hash:
                return Rejected("TERMS_CHANGED", "the signature is over different terms")
            sig = Signature(ctx.actor, s.terms_hash, ctx.now)
            record = _record(deal, sig, inp)
            match s:
                case Proposed():
                    return Changed(PartiallySigned(s.terms_hash, s.expires_at, sig), "Signed", record)
                case PartiallySigned():
                    if s.first.party == ctx.actor:
                        return NoOp("DUPLICATE_FACT")
                    return _start_funding(deal, s, sig, ctx, record)
                case _:
                    assert_never(s)
        case TimerFired():
            if inp.timer != "PROPOSAL" or ctx.now < s.expires_at:
                return NoOp("STALE_TIMER")
            return Changed(Expired(ctx.now, ()), "ProposalExpired", (Notify("SELLER", "EXPIRED"),))
        case Cancel():
            if ctx.actor in ("SYSTEM", "MEDIATOR"):
                return Rejected("WRONG_ACTOR", "only a party cancels")
            return Changed(Cancelled(ctx.now, ctx.actor), "Cancelled", (Notify(_other(ctx.actor), "CANCELLED"),))
        case (
            Propose()
            | ChargeIssued()
            | ChargeSettled()
            | IssueHandoverPass()
            | ConfirmHandover()
            | PayoutConfirmed()
            | OpenDispute()
            | AddEvidence()
            | Rule()
        ):
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _record(deal: Deal, sig: Signature, inp: Sign) -> tuple[Effect, ...]:
    """The evidence of who agreed, written with the state. A Sign without evidence records none."""
    if inp.evidence is None:
        return ()
    c = deal.terms.contract
    template, version = ("LEGACY", 0) if c is None else (c.category, c.version)
    return (RecordSignature(sig.party, sig.terms_hash, template, version, inp.evidence, sig.at),)


def _start_funding(
    deal: Deal, s: PartiallySigned, second: Signature, ctx: Ctx, record: tuple[Effect, ...] = ()
) -> Changed:
    deadline = ctx.now + deal.policy.funding_ttl_ms
    amount = deal.terms.amount
    return Changed(
        AwaitingFunds(s.terms_hash, (s.first, second), amount, ZERO, deadline, None, ()),
        "BothSigned",
        (
            RequestCodiCharge(amount, f"TratoSeguro {deal.id[:8]}", deal.policy.qr_expiration_s),
            ScheduleTimer("FUNDING", deadline),
            Notify("BUYER", "FUNDING_REQUESTED"),
            *record,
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
                leg = late_leg(deal, inp.transaction_id, excess)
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
            return settle(deal, s.received, ZERO, s.received, "FUNDING_LAPSED_PARTIAL", s.credited, ())
        case Cancel():
            if ctx.actor in ("SYSTEM", "MEDIATOR"):
                return Rejected("WRONG_ACTOR", "only a party cancels")
            if s.received != ZERO:
                return Rejected("HAS_FUNDS", "money is already held for this deal; it ends by its funding deadline")
            return Changed(
                Cancelled(ctx.now, ctx.actor, s.credited),
                "Cancelled",
                (Notify(_other(ctx.actor), "CANCELLED"),),
            )
        case (
            Propose()
            | Sign()
            | IssueHandoverPass()
            | ConfirmHandover()
            | PayoutConfirmed()
            | OpenDispute()
            | AddEvidence()
            | Rule()
        ):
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
            return settle(deal, s.funded, s.funded, ZERO, "HANDOVER_CONFIRMED", s.credited, s.refunding)
        case ChargeSettled():
            return late_funds(deal, s, inp)
        case TimerFired():
            if inp.timer != "MEETUP" or ctx.now < s.meetup_deadline:
                return NoOp("STALE_TIMER")
            return settle(deal, s.funded, ZERO, s.funded, "MEETUP_DEADLINE_MISSED", s.credited, s.refunding)
        case PayoutConfirmed():
            return late_refund_paid(deal, s, inp)
        case OpenDispute():
            return open_dispute(deal, s, inp, ctx)
        case Propose() | Sign() | Cancel() | ChargeIssued() | AddEvidence() | Rule():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _settling(deal: Deal, s: Settling, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case PayoutConfirmed():
            leg = next((leg for leg in s.pending if leg.payout_id == inp.payout_id), None)
            if leg is None:
                return late_refund_paid(deal, s, inp)
            post = LedgerPost(ledger.post("PAYOUT", ledger.payable(deal.id, leg.to), [(ledger.CLEARING, leg.amount)]))
            pending = tuple(p for p in s.pending if p.payout_id != inp.payout_id)
            if pending:
                return Changed(replace(s, pending=pending), "PayoutConfirmed", (post,))
            receipts = (Notify("BUYER", "RECEIPT"), Notify("SELLER", "RECEIPT"))
            return Changed(Closed(s.settlement, ctx.now, s.credited, s.refunding), "Closed", (post, *receipts))
        case ChargeSettled():
            return late_funds(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case Cancel():
            return _reject(s, inp)
        case OpenDispute() | AddEvidence() | Rule():
            return _reject(s, inp)
        case Propose() | Sign() | ChargeIssued() | IssueHandoverPass() | ConfirmHandover():
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _terminal(deal: Deal, s: Closed | Expired, inp: DealInput) -> Transition:
    match inp:
        case ChargeSettled():
            return late_funds(deal, s, inp)
        case PayoutConfirmed():
            return late_refund_paid(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case (
            Propose()
            | Sign()
            | Cancel()
            | ChargeIssued()
            | IssueHandoverPass()
            | ConfirmHandover()
            | OpenDispute()
            | AddEvidence()
            | Rule()
        ):
            return _reject(s, inp)
        case _:
            assert_never(inp)


def _cancelled(deal: Deal, s: Cancelled, inp: DealInput) -> Transition:
    match inp:
        case ChargeSettled():
            return late_funds(deal, s, inp)
        case PayoutConfirmed():
            return late_refund_paid(deal, s, inp)
        case TimerFired():
            return NoOp("STALE_TIMER")
        case (
            Propose()
            | Sign()
            | Cancel()
            | ChargeIssued()
            | IssueHandoverPass()
            | ConfirmHandover()
            | OpenDispute()
            | AddEvidence()
            | Rule()
        ):
            return _reject(s, inp)
        case _:
            assert_never(inp)
