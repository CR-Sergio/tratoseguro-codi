"""One test per row of the transitions table of docs/design/disputes.md, and one per rejection."""

from dataclasses import replace

import pytest
from builders import DEAL_ID, T0, new_deal, step
from test_transition import HOUR, funded

from trato.codec import decode, encode
from trato.domain import ledger
from trato.domain.edges import can_hold_money, public_status
from trato.domain.model import (
    Actor,
    AddEvidence,
    Cancel,
    Changed,
    Charge,
    ChargeIssued,
    ChargeSettled,
    Closed,
    ConfirmHandover,
    Ctx,
    Deal,
    DealInput,
    Disputed,
    DisputeRules,
    FileEvidence,
    FundedInPerson,
    IndexDispute,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    Notify,
    OpenDispute,
    PayoutConfirmed,
    Propose,
    Proposed,
    Rejected,
    RequestPayout,
    Rule,
    Ruling,
    ScheduleTimer,
    Settlement,
    Settling,
    Sign,
    TimerFired,
)
from trato.domain.money import ZERO, Mxn, parse_mxn
from trato.domain.settle import pass_hash
from trato.domain.transition import transition
from trato.domain.transition_disputed import evidence_digest
from trato.handlers.wiring import default_policy

OPEN = OpenDispute("Entregué la bici y no responde", ("a" * 64,))
ANSWER = AddEvidence("Nunca llegó", ())
RULE_RELEASE = Rule("RELEASE", "acct-m", "El comprador no respondió")
RULE_REFUND = Rule("REFUND", "acct-m", "No hay prueba de entrega")
RULES = DisputeRules(24 * HOUR, 48 * HOUR, 3)


def opened(at: int = T0 + HOUR) -> Deal:
    d, r = step(funded(), OPEN, "SELLER", at)
    assert isinstance(r, Changed) and isinstance(d.state, Disputed)
    return d


def state(d: Deal) -> Disputed:
    assert isinstance(d.state, Disputed)
    return d.state


def answered() -> Deal:
    d, r = step(opened(), ANSWER, "BUYER", T0 + 2 * HOUR)
    assert isinstance(r, Changed)
    return d


def not_(*ok: Actor) -> list[Actor]:
    every: list[Actor] = ["BUYER", "SELLER", "SYSTEM", "MEDIATOR"]
    return [a for a in every if a not in ok]


def rejected(deal: Deal, inp: DealInput, actor: Actor, now: int, code: str) -> None:
    r = transition(deal, inp, ctx(now, actor))
    assert isinstance(r, Rejected) and r.code == code, r


def ctx(now: int, actor: Actor):

    return Ctx(now, actor)


# ---- opening ----
def test_the_seller_opens_before_the_meetup_deadline() -> None:
    f = funded()
    now = T0 + HOUR
    r = transition(f, OPEN, ctx(now, "SELLER"))
    assert isinstance(r, Changed) and r.event == "DisputeOpened"
    s = r.next
    assert isinstance(s, Disputed) and isinstance(f.state, FundedInPerson)
    assert (s.funded, s.opened_at, s.answer_by) == (f.state.funded, now, now + 24 * HOUR)
    assert s.decide_by == max(f.state.meetup_deadline, now + 48 * HOUR) >= f.state.meetup_deadline
    assert s.entries[0].by == "SELLER" and s.entries[0].digest == evidence_digest(OPEN.statement, OPEN.photos)
    assert r.effects == (
        FileEvidence("SELLER", OPEN.statement, OPEN.photos, now),
        IndexDispute(now),
        ScheduleTimer("DISPUTE", s.decide_by),
        Notify("BUYER", "DISPUTE_OPENED"),
    )
    assert not any(isinstance(e, LedgerPost) for e in r.effects)


def test_decide_by_is_never_before_the_meetup_deadline() -> None:
    f = funded()
    assert isinstance(f.state, FundedInPerson)
    late = f.state.meetup_deadline - 1  # 48 h would end at the deadline + 48 h - 1, later than the deadline
    d, _ = step(f, OPEN, "SELLER", late)
    assert state(d).decide_by == late + 48 * HOUR
    short = replace(f, policy=replace(f.policy, disputes=DisputeRules(HOUR, 1, 3)))
    d, _ = step(short, OPEN, "SELLER", T0 + HOUR)
    assert state(d).decide_by == f.state.meetup_deadline


def test_only_the_seller_opens() -> None:
    for actor in not_("SELLER"):
        rejected(funded(), OPEN, actor, T0 + HOUR, "WRONG_ACTOR")


def test_a_deal_signed_before_disputes_answers_disputes_off() -> None:
    f = funded()
    old = replace(f, policy=replace(f.policy, disputes=None))
    rejected(old, OPEN, "SELLER", T0 + HOUR, "DISPUTES_OFF")


def test_opening_at_or_after_the_meetup_deadline_is_over() -> None:
    f = funded()
    assert isinstance(f.state, FundedInPerson)
    rejected(f, OPEN, "SELLER", f.state.meetup_deadline, "MEETUP_OVER")
    rejected(f, OPEN, "SELLER", f.state.meetup_deadline + 1, "MEETUP_OVER")
    assert isinstance(transition(f, OPEN, ctx(f.state.meetup_deadline - 1, "SELLER")), Changed)


def test_a_repeated_opening_is_a_noop_and_another_is_rejected() -> None:
    d = opened()
    assert transition(d, OPEN, ctx(T0 + 2 * HOUR, "SELLER")) == NoOp("DUPLICATE_FACT")
    rejected(d, OpenDispute("otra cosa", ()), "SELLER", T0 + 2 * HOUR, "NOT_ACCEPTED_IN_STATE")
    rejected(d, OPEN, "BUYER", T0 + 2 * HOUR, "NOT_ACCEPTED_IN_STATE")


def test_other_states_reject_the_three_new_inputs() -> None:
    from builders import new_deal
    from test_transition import charged, signed

    for deal in (new_deal(), signed(), charged()):
        for inp in (OPEN, ANSWER, RULE_REFUND):
            for actor in not_("SYSTEM"):
                r = transition(deal, inp, ctx(T0, actor))
                assert isinstance(r, Rejected), (deal.state, inp)
    f = funded()
    rejected(f, ANSWER, "BUYER", T0, "NOT_ACCEPTED_IN_STATE")
    rejected(f, RULE_REFUND, "MEDIATOR", T0, "NOT_ACCEPTED_IN_STATE")


def test_a_dispute_timer_outside_disputed_is_a_noop() -> None:
    assert transition(funded(), TimerFired("DISPUTE"), ctx(T0 + 1000 * HOUR, "SYSTEM")) == NoOp("STALE_TIMER")


# ---- evidence ----
def test_a_party_files_evidence_and_the_other_is_told() -> None:
    d = opened()
    r = transition(d, ANSWER, ctx(T0 + 2 * HOUR, "BUYER"))
    assert isinstance(r, Changed) and r.event == "EvidenceAdded"
    assert r.effects == (FileEvidence("BUYER", "Nunca llegó", (), T0 + 2 * HOUR), Notify("SELLER", "DISPUTE_EVIDENCE"))
    assert isinstance(r.next, Disputed) and len(r.next.entries) == 2
    r = transition(d, AddEvidence("más fotos", ()), ctx(T0 + 2 * HOUR, "SELLER"))
    assert isinstance(r, Changed) and r.effects[1] == Notify("BUYER", "DISPUTE_EVIDENCE")


def test_a_repeated_entry_is_a_noop_even_at_the_limit() -> None:
    d = answered()
    assert transition(d, ANSWER, ctx(T0 + 3 * HOUR, "BUYER")) == NoOp("DUPLICATE_FACT")
    assert transition(d, AddEvidence(OPEN.statement, OPEN.photos), ctx(T0 + 3 * HOUR, "SELLER")) == NoOp(
        "DUPLICATE_FACT"
    )
    last = AddEvidence("s1", ())
    for i in range(2):
        d, _ = step(d, AddEvidence(f"s{i}", ()), "SELLER", T0 + 3 * HOUR)
    assert [e.by for e in state(d).entries].count("SELLER") == RULES.max_entries
    assert transition(d, last, ctx(T0 + 4 * HOUR, "SELLER")) == NoOp("DUPLICATE_FACT")
    rejected(d, AddEvidence("a new one", ()), "SELLER", T0 + 4 * HOUR, "EVIDENCE_LIMIT")


def test_new_photos_with_the_same_words_are_a_new_entry() -> None:
    d, _ = step(opened(), AddEvidence("mismo texto", ()), "BUYER", T0 + 2 * HOUR)
    r = transition(d, AddEvidence("mismo texto", ("b" * 64,)), ctx(T0 + 3 * HOUR, "BUYER"))
    assert isinstance(r, Changed) and isinstance(r.next, Disputed) and len(r.next.entries) == 3


def test_the_funding_payment_replayed_during_a_dispute_is_not_new_money() -> None:
    r = transition(opened(), ChargeSettled("tx1", "qr1", parse_mxn("1500.00")), ctx(T0 + 2 * HOUR, "SYSTEM"))
    assert r == NoOp("DUPLICATE_FACT"), r


def test_a_party_has_at_most_max_entries_the_opening_included() -> None:
    d = opened()
    for i in range(2):
        d, r = step(d, AddEvidence(f"s{i}", ()), "SELLER", T0 + 2 * HOUR)
        assert isinstance(r, Changed)
    assert [e.by for e in state(d).entries].count("SELLER") == 3
    rejected(d, AddEvidence("one more", ()), "SELLER", T0 + 2 * HOUR, "EVIDENCE_LIMIT")
    _d2, r = step(d, AddEvidence("buyer still can", ()), "BUYER", T0 + 2 * HOUR)  # the limit is per party
    assert isinstance(r, Changed)


def test_evidence_at_decide_by_is_over() -> None:
    d = opened()
    by = state(d).decide_by
    rejected(d, ANSWER, "BUYER", by, "DISPUTE_OVER")
    assert isinstance(transition(d, ANSWER, ctx(by - 1, "BUYER")), Changed)


def test_the_mediator_and_the_system_file_no_evidence() -> None:
    for actor in not_("BUYER", "SELLER"):
        rejected(opened(), ANSWER, actor, T0 + 2 * HOUR, "WRONG_ACTOR")


# ---- rulings ----
def test_a_refund_ruling_passes_at_once_and_pays_the_buyer() -> None:
    d = opened()
    r = transition(d, RULE_REFUND, ctx(T0 + HOUR, "MEDIATOR"))
    assert isinstance(r, Changed) and r.event == "DisputeRuled"
    s = r.next
    assert isinstance(s, Settling)
    assert s.settlement == Settlement(
        ZERO, parse_mxn("1500.00"), ZERO, "DISPUTE_RULING", Ruling("REFUND", "acct-m", RULE_REFUND.note, T0 + HOUR)
    )
    [post] = [e.tx for e in r.effects if isinstance(e, LedgerPost)]
    assert post.reason == "DISPUTE_RULING" and ledger.tx_sum(post) == ZERO
    assert [e.account for e in post.entries] == [ledger.hold(DEAL_ID), ledger.payable(DEAL_ID, "BUYER")]
    assert [e.leg.to for e in r.effects if isinstance(e, RequestPayout)] == ["BUYER"]
    assert r.effects[-2:] == (Notify("BUYER", "RULED_REFUND"), Notify("SELLER", "RULED_REFUND"))


def test_a_release_waits_for_the_answer_or_answer_by() -> None:
    d = opened()
    answer_by = state(d).answer_by
    rejected(d, RULE_RELEASE, "MEDIATOR", answer_by - 1, "AWAITING_ANSWER")
    r = transition(d, RULE_RELEASE, ctx(answer_by, "MEDIATOR"))
    assert isinstance(r, Changed) and isinstance(r.next, Settling)
    assert r.next.settlement.to_seller == parse_mxn("1500.00") and r.next.settlement.to_buyer == ZERO
    assert r.effects[-2:] == (Notify("BUYER", "RULED_RELEASE"), Notify("SELLER", "RULED_RELEASE"))
    r = transition(answered(), RULE_RELEASE, ctx(T0 + 3 * HOUR, "MEDIATOR"))  # the buyer answered
    assert isinstance(r, Changed)


def test_a_seller_entry_is_not_the_buyers_answer() -> None:
    d, _ = step(opened(), AddEvidence("more", ()), "SELLER", T0 + 2 * HOUR)
    rejected(d, RULE_RELEASE, "MEDIATOR", T0 + 3 * HOUR, "AWAITING_ANSWER")


def test_a_ruling_at_decide_by_is_over() -> None:
    d = answered()
    by = state(d).decide_by
    rejected(d, RULE_RELEASE, "MEDIATOR", by, "DISPUTE_OVER")
    rejected(d, RULE_REFUND, "MEDIATOR", by + 1, "DISPUTE_OVER")
    assert isinstance(transition(d, RULE_REFUND, ctx(by - 1, "MEDIATOR")), Changed)


def test_only_the_mediator_rules() -> None:
    for actor in not_("MEDIATOR"):
        rejected(answered(), RULE_REFUND, actor, T0 + 3 * HOUR, "WRONG_ACTOR")


# ---- the lapse ----
def test_the_dispute_timer_is_stale_before_decide_by_and_refunds_at_it() -> None:
    d = opened()
    by = state(d).decide_by
    assert transition(d, TimerFired("DISPUTE"), ctx(by - 1, "SYSTEM")) == NoOp("STALE_TIMER")
    r = transition(d, TimerFired("DISPUTE"), ctx(by, "SYSTEM"))
    assert isinstance(r, Changed) and r.event == "DisputeLapsed" and isinstance(r.next, Settling)
    assert r.next.settlement == Settlement(ZERO, parse_mxn("1500.00"), ZERO, "DISPUTE_LAPSED")
    assert r.effects[-2:] == (Notify("BUYER", "DISPUTE_LAPSED"), Notify("SELLER", "DISPUTE_LAPSED"))
    [post] = [e.tx for e in r.effects if isinstance(e, LedgerPost)]
    assert post.reason == "DISPUTE_LAPSED"


def test_the_meetup_timer_does_nothing_during_a_dispute() -> None:
    d = opened()
    assert transition(d, TimerFired("MEETUP"), ctx(T0 + 1000 * HOUR, "SYSTEM")) == NoOp("STALE_TIMER")
    assert transition(d, TimerFired("FUNDING"), ctx(T0 + 1000 * HOUR, "SYSTEM")) == NoOp("STALE_TIMER")


# ---- the pass still works ----
def test_the_buyer_issues_a_pass_and_the_seller_scans_it() -> None:
    d, r = step(opened(), IssueHandoverPass(pass_hash("p")), "BUYER", T0 + 2 * HOUR)
    assert isinstance(r, Changed) and r.event == "PassIssued" and r.effects == ()
    r = transition(d, ConfirmHandover("p"), ctx(T0 + 3 * HOUR, "SELLER"))
    assert isinstance(r, Changed) and isinstance(r.next, Settling)
    assert r.next.settlement == Settlement(parse_mxn("1500.00"), ZERO, ZERO, "HANDOVER_CONFIRMED")
    assert r.effects[-2:] == (Notify("BUYER", "RELEASED"), Notify("SELLER", "RELEASED"))


def test_the_pass_carried_from_the_funded_deal_still_works() -> None:
    f, _ = step(funded(), IssueHandoverPass(pass_hash("p")), "BUYER")
    d, _ = step(f, OPEN, "SELLER", T0 + HOUR)
    assert state(d).pass_hash == pass_hash("p")
    assert isinstance(transition(d, ConfirmHandover("p"), ctx(T0 + 2 * HOUR, "SELLER")), Changed)


def test_pass_rejections_in_a_dispute() -> None:
    d = opened()
    rejected(d, ConfirmHandover("p"), "SELLER", T0 + 2 * HOUR, "NO_HANDOVER_PASS")
    rejected(d, IssueHandoverPass("x"), "SELLER", T0 + 2 * HOUR, "WRONG_ACTOR")
    d, _ = step(d, IssueHandoverPass(pass_hash("p")), "BUYER", T0 + 2 * HOUR)
    rejected(d, ConfirmHandover("nope"), "SELLER", T0 + 2 * HOUR, "BAD_HANDOVER_PASS")
    for actor in not_("SELLER"):
        rejected(d, ConfirmHandover("p"), actor, T0 + 2 * HOUR, "WRONG_ACTOR")


def test_the_mediator_cannot_issue_a_pass() -> None:
    rejected(opened(), IssueHandoverPass("x"), "MEDIATOR", T0 + 2 * HOUR, "WRONG_ACTOR")
    rejected(funded(), IssueHandoverPass("x"), "MEDIATOR", T0 + 2 * HOUR, "WRONG_ACTOR")
    rejected(funded(), ConfirmHandover("x"), "MEDIATOR", T0 + 2 * HOUR, "WRONG_ACTOR")


# ---- late funds ----
def test_a_late_payment_during_a_dispute_goes_back_and_its_confirm_works() -> None:
    d = opened()
    r = transition(d, ChargeSettled("late1", "qr1", Mxn(70_000)), ctx(T0 + 2 * HOUR, "SYSTEM"))
    assert isinstance(r, Changed) and r.event == "LateFundsRecorded" and isinstance(r.next, Disputed)
    assert [type(e).__name__ for e in r.effects] == ["LedgerPost", "RequestPayout", "Notify"]
    assert len(r.next.refunding) == 1 and r.next.credited[-1] == "late1"
    assert r.next.funded == state(d).funded  # the hold is untouched
    d2 = replace(d, state=r.next)
    assert transition(d2, ChargeSettled("late1", "qr1", Mxn(70_000)), ctx(T0 + 3 * HOUR, "SYSTEM")) == NoOp(
        "DUPLICATE_FACT"
    )
    leg = r.next.refunding[0]
    c = transition(d2, PayoutConfirmed(leg.payout_id), ctx(T0 + 3 * HOUR, "SYSTEM"))
    assert isinstance(c, Changed) and isinstance(c.next, Disputed) and c.next.refunding == ()
    assert transition(d2, PayoutConfirmed("unknown"), ctx(T0 + 3 * HOUR, "SYSTEM")) == NoOp("DUPLICATE_FACT")


def test_the_late_refund_legs_travel_into_settling() -> None:
    d = opened()
    r = transition(d, ChargeSettled("late1", "qr1", Mxn(70_000)), ctx(T0 + 2 * HOUR, "SYSTEM"))
    assert isinstance(r, Changed)
    d2 = replace(d, state=r.next)
    s = transition(d2, RULE_REFUND, ctx(T0 + 3 * HOUR, "MEDIATOR"))
    assert isinstance(s, Changed) and isinstance(s.next, Settling)
    assert s.next.refunding == state(d2).refunding and s.next.credited == state(d2).credited


# ---- rejections ----
def test_disputed_rejects_propose_sign_cancel_and_charge_issued() -> None:
    d = opened()
    for inp in (Propose(), Sign("x"), Cancel(), ChargeIssued(Charge("q", "s", T0), None)):
        for actor in not_():
            rejected(d, inp, actor, T0 + 2 * HOUR, "NOT_ACCEPTED_IN_STATE")


def test_the_mediator_cannot_sign_or_cancel_a_deal() -> None:
    from test_transition import signed

    d, _ = step(new_deal(), Propose(), "SELLER")
    assert isinstance(d.state, Proposed)
    rejected(d, Sign(d.state.terms_hash), "MEDIATOR", T0, "WRONG_ACTOR")
    rejected(d, Cancel(), "MEDIATOR", T0, "WRONG_ACTOR")
    rejected(signed(), Cancel(), "MEDIATOR", T0, "WRONG_ACTOR")


# ---- the settlement check ----
def test_a_settlement_with_a_mismatched_ruling_raises() -> None:
    ruling = Ruling("RELEASE", "m", "n", T0)
    one, zero = parse_mxn("1.00"), ZERO
    Settlement(one, zero, zero, "DISPUTE_RULING", ruling)
    with pytest.raises(ValueError):
        Settlement(zero, one, zero, "DISPUTE_RULING", ruling)  # release outcome, paid the buyer
    with pytest.raises(ValueError):
        Settlement(one, zero, zero, "DISPUTE_RULING", Ruling("REFUND", "m", "n", T0))
    with pytest.raises(ValueError):
        Settlement(one, zero, zero, "DISPUTE_RULING")  # a ruling reason without a ruling
    with pytest.raises(ValueError):
        Settlement(one, zero, zero, "HANDOVER_CONFIRMED", ruling)  # a ruling on another reason
    with pytest.raises(ValueError):
        Settlement(one, one, zero, "DISPUTE_RULING", ruling)  # a split


# ---- a deal written by main ----
def _main_deal(state: dict[str, object]) -> object:
    mxn = lambda c: {"_t": "Mxn", "centavos": c}  # noqa: E731
    return {
        "_t": "Deal",
        "id": DEAL_ID,
        "version": 0,
        "created_at": T0,
        "terms": {"_t": "Terms", "title": "Bici", "amount": mxn(150_000), "delivery": "IN_PERSON_QR", "photos": []},
        "policy": {
            "_t": "Policy",
            "max_amount": mxn(1_000_000),
            "proposal_ttl_ms": 1,
            "funding_ttl_ms": 1,
            "meetup_ttl_ms": 72 * HOUR,
            "qr_expiration_s": 360,
        },
        "state": state,
    }


def test_a_deal_json_written_by_main_decodes_and_answers_disputes_off() -> None:
    raw = _main_deal(
        {
            "_t": "FundedInPerson",
            "funded": {"_t": "Mxn", "centavos": 150_000},
            "meetup_deadline": T0 + 72 * HOUR,
            "pass_hash": None,
            "credited": ["tx1"],
            "refunding": [],
        }
    )
    deal = decode(raw)
    assert isinstance(deal, Deal) and deal.policy.disputes is None
    rejected(deal, OPEN, "SELLER", T0 + HOUR, "DISPUTES_OFF")


def test_a_closed_settlement_written_by_main_decodes_without_a_ruling() -> None:
    closed = {
        "_t": "Closed",
        "settlement": {
            "_t": "Settlement",
            "to_seller": {"_t": "Mxn", "centavos": 150_000},
            "to_buyer": {"_t": "Mxn", "centavos": 0},
            "fee": {"_t": "Mxn", "centavos": 0},
            "reason": "HANDOVER_CONFIRMED",
        },
        "closed_at": T0,
        "credited": ["tx1"],
        "refunding": [],
    }
    deal = decode(_main_deal(closed))
    assert isinstance(deal, Deal) and isinstance(deal.state, Closed) and deal.state.settlement.ruling is None


def test_a_disputed_deal_has_the_srs_status_and_cannot_be_hidden() -> None:
    assert public_status(opened().state) == "DISPUTED"
    assert can_hold_money(opened().state)


def test_the_default_policy_sets_the_dispute_windows_in_its_hour_unit() -> None:
    assert default_policy().disputes == RULES
    assert default_policy(1000).disputes == DisputeRules(24_000, 48_000, 3)


def test_every_dispute_state_round_trips_through_the_codec() -> None:
    d = opened()
    s = state(d)
    ruling = Ruling("RELEASE", "acct-m", "n", T0)
    closed = Settlement(s.funded, ZERO, ZERO, "DISPUTE_RULING", ruling)
    for value in (s, s.entries[0], ruling, closed, RULES, default_policy(1)):
        assert decode(encode(value)) == value
    deal = replace(d, state=Settling(closed, (), ()))
    assert decode(encode(deal)) == deal
