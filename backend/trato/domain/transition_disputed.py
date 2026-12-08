"""The dispute branch of the state machine (shape A of docs/design/disputes.md): Disputed holds the whole amount
until a mediator's ruling, the DISPUTE timer at decide_by, or the scanned pass moves it."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from typing import assert_never

from trato.domain.model import (
    AddEvidence,
    Cancel,
    Changed,
    ChargeIssued,
    ChargeSettled,
    ConfirmHandover,
    Ctx,
    Deal,
    DealInput,
    Disputed,
    EvidenceRef,
    FileEvidence,
    FundedInPerson,
    IndexDispute,
    IssueHandoverPass,
    NoOp,
    Notify,
    OpenDispute,
    Party,
    PayoutConfirmed,
    Propose,
    Rejected,
    Rule,
    Ruling,
    ScheduleTimer,
    Sign,
    TimerFired,
    Transition,
)
from trato.domain.money import ZERO
from trato.domain.settle import late_funds, late_refund_paid, pass_hash, settle


def evidence_digest(statement: str, photos: tuple[str, ...]) -> str:
    canonical = json.dumps({"statement": statement, "photos": list(photos)}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()


def _party(actor: str) -> Party | None:
    return "BUYER" if actor == "BUYER" else "SELLER" if actor == "SELLER" else None


def open_dispute(deal: Deal, s: FundedInPerson, inp: OpenDispute, ctx: Ctx) -> Transition:
    if ctx.actor != "SELLER":
        return Rejected("WRONG_ACTOR", "only the seller opens a dispute")
    rules = deal.policy.disputes
    if rules is None:
        return Rejected("DISPUTES_OFF", "this deal was signed under rules without disputes")
    if ctx.now >= s.meetup_deadline:
        return Rejected("MEETUP_OVER", "the meetup deadline passed; the money goes back to the buyer")
    decide_by = max(s.meetup_deadline, ctx.now + rules.decision_ms)
    opened = Disputed(
        s.funded,
        ctx.now,
        ctx.now + rules.answer_ms,
        decide_by,
        (EvidenceRef("SELLER", evidence_digest(inp.statement, inp.photos)),),
        s.pass_hash,
        s.credited,
        s.refunding,
    )
    return Changed(
        opened,
        "DisputeOpened",
        (
            FileEvidence("SELLER", inp.statement, inp.photos, ctx.now),
            IndexDispute(ctx.now),
            ScheduleTimer("DISPUTE", decide_by),
            Notify("BUYER", "DISPUTE_OPENED"),
        ),
    )


def _add_evidence(deal: Deal, s: Disputed, inp: AddEvidence, ctx: Ctx) -> Transition:
    party = _party(ctx.actor)
    if party is None:
        return Rejected("WRONG_ACTOR", "only a party files evidence")
    rules = deal.policy.disputes
    if rules is None:
        return Rejected("DISPUTES_OFF", "this deal was signed under rules without disputes")
    if ctx.now >= s.decide_by:
        return Rejected("DISPUTE_OVER", "the time to decide is over")
    ref = EvidenceRef(party, evidence_digest(inp.statement, inp.photos))
    if ref in s.entries:
        return NoOp("DUPLICATE_FACT")
    if sum(1 for e in s.entries if e.by == party) >= rules.max_entries:
        return Rejected("EVIDENCE_LIMIT", f"each party files at most {rules.max_entries} entries")
    other: Party = "SELLER" if party == "BUYER" else "BUYER"
    return Changed(
        replace(s, entries=(*s.entries, ref)),
        "EvidenceAdded",
        (FileEvidence(party, inp.statement, inp.photos, ctx.now), Notify(other, "DISPUTE_EVIDENCE")),
    )


def _rule(deal: Deal, s: Disputed, inp: Rule, ctx: Ctx) -> Transition:
    if ctx.actor != "MEDIATOR":
        return Rejected("WRONG_ACTOR", "only a mediator rules")
    if ctx.now >= s.decide_by:
        return Rejected("DISPUTE_OVER", "the time to decide is over")
    ruling = Ruling(inp.outcome, inp.mediator, inp.note, ctx.now)
    match inp.outcome:
        case "RELEASE":
            answered = any(e.by == "BUYER" for e in s.entries)
            if ctx.now < s.answer_by and not answered:
                return Rejected("AWAITING_ANSWER", "the buyer has not answered and still has time")
            to_seller, to_buyer = s.funded, ZERO
        case "REFUND":
            to_seller, to_buyer = ZERO, s.funded
        case _:
            assert_never(inp.outcome)
    return settle(
        deal, s.funded, to_seller, to_buyer, "DISPUTE_RULING", s.credited, s.refunding, ruling, "DisputeRuled"
    )


def disputed(deal: Deal, s: Disputed, inp: DealInput, ctx: Ctx) -> Transition:
    match inp:
        case OpenDispute():
            if ctx.actor == "SELLER" and s.entries[0] == EvidenceRef(
                "SELLER", evidence_digest(inp.statement, inp.photos)
            ):
                return NoOp("DUPLICATE_FACT")
            return Rejected("NOT_ACCEPTED_IN_STATE", "this deal already has a dispute")
        case AddEvidence():
            return _add_evidence(deal, s, inp, ctx)
        case Rule():
            return _rule(deal, s, inp, ctx)
        case TimerFired():
            if inp.timer != "DISPUTE" or ctx.now < s.decide_by:
                return NoOp("STALE_TIMER")
            return settle(
                deal, s.funded, ZERO, s.funded, "DISPUTE_LAPSED", s.credited, s.refunding, event="DisputeLapsed"
            )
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
        case PayoutConfirmed():
            return late_refund_paid(deal, s, inp)
        case Propose() | Sign() | Cancel() | ChargeIssued():
            return Rejected("NOT_ACCEPTED_IN_STATE", f"Disputed does not accept {type(inp).__name__}")
        case _:
            assert_never(inp)
