"""F-26: money that reaches a deal that can no longer use it goes back to the buyer by itself."""

import json
from collections.abc import Callable

import pytest
from builders import DEAL_ID, T0, step
from conftest import Env
from test_late_funds import closed, expired
from test_slice import sign_both
from test_transition import HOUR, charged, funded, signed

from trato import ops
from trato.codec import decode
from trato.domain import ledger
from trato.domain.edges import TRANSITION_EDGES, can_hold_money
from trato.domain.model import (
    Cancel,
    Cancelled,
    Changed,
    ChargeSettled,
    Closed,
    ConfirmHandover,
    Deal,
    Expired,
    FundedInPerson,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    Notify,
    PayoutConfirmed,
    PayoutLeg,
    Rejected,
    RequestPayout,
    Settling,
    TimerFired,
)
from trato.domain.money import ZERO, parse_mxn
from trato.domain.transition import pass_hash
from trato.handlers import timers

AMOUNT = parse_mxn("1500.00")
LATE = ChargeSettled("tx2", "qr1", AMOUNT)
LEG = PayoutLeg(f"{DEAL_ID}:LATE:tx2", "BUYER", AMOUNT)


def settling() -> Deal:
    d, _ = step(funded(), IssueHandoverPass(pass_hash("p")), "BUYER")
    d, r = step(d, ConfirmHandover("p"), "SELLER")
    assert isinstance(d.state, Settling), r
    return d


def cancelled() -> Deal:
    d, r = step(signed(), Cancel(), "BUYER")
    assert isinstance(d.state, Cancelled), r
    return d


def refunding(d: Deal) -> tuple[PayoutLeg, ...]:
    assert isinstance(d.state, FundedInPerson | Settling | Closed | Expired | Cancelled)
    return d.state.refunding


STATES: list[Callable[[], Deal]] = [funded, settling, closed, expired, cancelled]


@pytest.mark.parametrize("make", STATES)
def test_a_late_payment_gets_one_deterministic_refund_leg(make: Callable[[], Deal]) -> None:
    d = make()
    d2, r = step(d, LATE, "SYSTEM")
    assert isinstance(r, Changed) and r.event == "LateFundsRecorded"
    assert refunding(d2) == (LEG,)
    assert [e.leg for e in r.effects if isinstance(e, RequestPayout)] == [LEG]
    assert Notify("BUYER", "LATE_FUNDS") in r.effects
    [post] = [e.tx for e in r.effects if isinstance(e, LedgerPost)]
    assert post.reason == "LATE_FUNDS"
    assert {e.account: e.amount for e in post.entries} == {ledger.CLEARING: AMOUNT, ledger.late_funds(d.id): -AMOUNT}


@pytest.mark.parametrize("make", STATES)
def test_a_repeated_late_fact_never_makes_a_second_leg(make: Callable[[], Deal]) -> None:
    d2, _ = step(make(), LATE, "SYSTEM")
    d3, r = step(d2, LATE, "SYSTEM")
    assert r == NoOp("DUPLICATE_FACT") and d3 is d2
    d4, r = step(d2, ChargeSettled("tx3", "qr1", AMOUNT), "SYSTEM")
    assert isinstance(r, Changed) and [leg.payout_id for leg in refunding(d4)] == [LEG.payout_id, f"{DEAL_ID}:LATE:tx3"]


@pytest.mark.parametrize("make", STATES)
def test_confirming_the_leg_posts_late_refund_and_removes_it(make: Callable[[], Deal]) -> None:
    d2, _ = step(make(), LATE, "SYSTEM")
    d3, r = step(d2, PayoutConfirmed(LEG.payout_id), "SYSTEM")
    assert isinstance(r, Changed) and refunding(d3) == ()
    [post] = [e.tx for e in r.effects if isinstance(e, LedgerPost)]
    assert post.reason == "LATE_REFUND"
    assert {e.account: e.amount for e in post.entries} == {ledger.late_funds(d2.id): AMOUNT, ledger.CLEARING: -AMOUNT}
    assert type(d3.state) is type(d2.state)
    again, r = step(d3, PayoutConfirmed(LEG.payout_id), "SYSTEM")
    assert r == NoOp("DUPLICATE_FACT") and again is d3


@pytest.mark.parametrize("make", [funded, settling, closed, expired, cancelled])
def test_a_confirm_for_an_id_that_is_not_pending_is_a_duplicate(make: Callable[[], Deal]) -> None:
    d = make()
    for payout_id in ("nope", f"{DEAL_ID}:LATE:tx9"):
        assert step(d, PayoutConfirmed(payout_id), "SYSTEM")[1] == NoOp("DUPLICATE_FACT")


def test_settling_closes_only_after_the_settlement_legs_and_carries_late_legs() -> None:
    d, _ = step(settling(), LATE, "SYSTEM")
    assert isinstance(d.state, Settling)
    [settle_leg] = d.state.pending
    d2, r = step(d, PayoutConfirmed(LEG.payout_id), "SYSTEM")
    assert isinstance(d2.state, Settling) and d2.state.pending == (settle_leg,) and d2.state.refunding == ()
    assert isinstance(r, Changed)
    d3, _ = step(d, PayoutConfirmed(settle_leg.payout_id), "SYSTEM", T0 + 5)
    assert isinstance(d3.state, Closed) and d3.state.refunding == (LEG,) and d3.state.closed_at == T0 + 5
    assert can_hold_money(d3.state)
    d4, _ = step(d3, PayoutConfirmed(LEG.payout_id), "SYSTEM")
    assert isinstance(d4.state, Closed) and d4.state.refunding == () and not can_hold_money(d4.state)


def test_settling_with_a_late_leg_pending_does_not_close_on_the_late_confirm_alone() -> None:
    d, _ = step(settling(), LATE, "SYSTEM")
    d2, _ = step(d, PayoutConfirmed(LEG.payout_id), "SYSTEM")
    assert isinstance(d2.state, Settling)


def test_late_legs_pending_at_settlement_are_carried_into_settling() -> None:
    d, _ = step(funded(), ChargeSettled("tx2", "qr1", AMOUNT), "SYSTEM")
    d, _ = step(d, IssueHandoverPass(pass_hash("p")), "BUYER")
    d, _ = step(d, ConfirmHandover("p"), "SELLER")
    assert isinstance(d.state, Settling) and d.state.refunding == (LEG,)
    d2, _ = step(funded(), ChargeSettled("tx2", "qr1", AMOUNT), "SYSTEM")
    d2, _ = step(d2, TimerFired("MEETUP"), "SYSTEM", T0 + 999 * HOUR)
    assert isinstance(d2.state, Settling) and d2.state.refunding == (LEG,)


def test_the_overpayment_excess_refunds_and_is_carried_into_funded() -> None:
    d, r = step(charged(), ChargeSettled("tx1", "qr1", parse_mxn("1600.00")), "SYSTEM")
    leg = PayoutLeg(f"{DEAL_ID}:LATE:tx1", "BUYER", parse_mxn("100.00"))
    assert isinstance(d.state, FundedInPerson) and d.state.refunding == (leg,)
    assert isinstance(r, Changed) and [e.leg for e in r.effects if isinstance(e, RequestPayout)] == [leg]
    d2, r = step(d, PayoutConfirmed(leg.payout_id), "SYSTEM")
    assert isinstance(d2.state, FundedInPerson) and d2.state.refunding == () and isinstance(r, Changed)
    assert d2.state.funded == AMOUNT


def test_an_exact_payment_has_no_refund_leg() -> None:
    d, r = step(charged(), ChargeSettled("tx1", "qr1", AMOUNT), "SYSTEM")
    assert isinstance(d.state, FundedInPerson) and d.state.refunding == ()
    assert isinstance(r, Changed) and not any(isinstance(e, RequestPayout) for e in r.effects)


def test_a_late_payment_without_a_positive_amount_is_rejected_after_cancel() -> None:
    assert isinstance(step(cancelled(), ChargeSettled("tx2", "qr1", ZERO), "SYSTEM")[1], Rejected)


@pytest.mark.parametrize("make", [signed, charged])
@pytest.mark.parametrize("actor", ["BUYER", "SELLER"])
def test_either_party_cancels_while_nothing_is_paid(make: Callable[[], Deal], actor: str) -> None:
    d, r = step(make(), Cancel(), actor)  # type: ignore[arg-type]
    assert isinstance(r, Changed) and r.event == "Cancelled"
    assert d.state == Cancelled(T0, actor)  # type: ignore[arg-type]
    assert r.effects == (Notify("SELLER" if actor == "BUYER" else "BUYER", "CANCELLED"),)


def test_cancel_with_partial_funds_is_rejected_has_funds() -> None:
    d, _ = step(charged(), ChargeSettled("tx1", "qr1", parse_mxn("500.00")), "SYSTEM")
    for actor in ("BUYER", "SELLER"):
        after, r = step(d, Cancel(), actor)
        assert after is d and isinstance(r, Rejected) and r.code == "HAS_FUNDS"


def test_the_system_cannot_cancel_a_signed_deal() -> None:
    assert step(signed(), Cancel(), "SYSTEM")[1] == Rejected("WRONG_ACTOR", "only a party cancels")


def test_a_payment_after_cancel_is_refunded_and_the_funding_timer_stays_a_noop() -> None:
    d = cancelled()
    assert step(d, TimerFired("FUNDING"), "SYSTEM", T0 + 99 * HOUR)[1] == NoOp("STALE_TIMER")
    d2, r = step(charged_then_cancelled(), LATE, "SYSTEM")
    assert isinstance(r, Changed) and refunding(d2) == (LEG,)


def charged_then_cancelled() -> Deal:
    d, _ = step(charged(), Cancel(), "SELLER")
    assert isinstance(d.state, Cancelled)
    return d


def test_can_hold_money_follows_pending_refund_legs() -> None:
    for make in (closed, expired, cancelled):
        d = make()
        assert not can_hold_money(d.state)
        d2, _ = step(d, LATE, "SYSTEM")
        assert can_hold_money(d2.state)
        d3, _ = step(d2, PayoutConfirmed(LEG.payout_id), "SYSTEM")
        assert not can_hold_money(d3.state)


def test_new_edges_are_declared() -> None:
    for edge in (
        ("AwaitingFunds", "Cancel", "Cancelled"),
        ("Cancelled", "ChargeSettled", "Cancelled"),
        ("FundedInPerson", "PayoutConfirmed", "FundedInPerson"),
        ("Closed", "PayoutConfirmed", "Closed"),
        ("Expired", "PayoutConfirmed", "Expired"),
        ("Cancelled", "PayoutConfirmed", "Cancelled"),
    ):
        assert edge in TRANSITION_EDGES


OLD_STORED = json.loads(
    '{"cancelled": {"_t": "Cancelled", "at": 3, "by": "BUYER"},'
    ' "closed": {"_t": "Closed", "closed_at": 9, "credited": ["tx1"], "settlement": {"_t": "Settlement",'
    ' "fee": {"_t": "Mxn", "centavos": 0}, "reason": "HANDOVER_CONFIRMED", "to_buyer": {"_t": "Mxn", "centavos": 0},'
    ' "to_seller": {"_t": "Mxn", "centavos": 100}}},'
    ' "expired": {"_t": "Expired", "at": 7, "credited": ["tx1"]},'
    ' "funded": {"_t": "FundedInPerson", "credited": ["tx1"], "funded": {"_t": "Mxn", "centavos": 100},'
    ' "meetup_deadline": 5, "pass_hash": null},'
    ' "settling": {"_t": "Settling", "credited": ["tx1"], "pending": [{"_t": "PayoutLeg",'
    ' "amount": {"_t": "Mxn", "centavos": 100}, "payout_id": "d:HANDOVER_CONFIRMED:SELLER", "to": "SELLER"}],'
    ' "settlement": {"_t": "Settlement", "fee": {"_t": "Mxn", "centavos": 0}, "reason": "HANDOVER_CONFIRMED",'
    ' "to_buyer": {"_t": "Mxn", "centavos": 0}, "to_seller": {"_t": "Mxn", "centavos": 100}}}}'
)


def test_deals_stored_before_this_change_still_decode_with_no_refunds() -> None:
    """The JSON above was written by `main` before F-26: none of these states has a `refunding` field."""
    states = {name: decode(raw) for name, raw in OLD_STORED.items()}
    for state in states.values():
        assert state.refunding == ()
    assert states["cancelled"] == Cancelled(3, "BUYER", (), ())
    assert states["settling"].credited == ("tx1",)


def test_slice_a_qr_paid_after_the_deal_expired_ends_refunded(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    env.clock[0] += 99 * HOUR
    assert timers.handler({"dealId": deal_id, "timer": "FUNDING"})["result"] == "Applied"
    assert env.call("GET", f"/deals/{deal_id}")["state"] == "Expired"
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body) == {"http": 200, "result": "LateFundsRecorded"}

    def balance(account: str) -> int:
        return sum(e.amount.centavos for tx in env.store.ledger(deal_id) for e in tx.entries if e.account == account)

    assert balance(ledger.late_funds(deal_id)) == -1
    report = "\n".join(ops_lines(env, deal_id))
    assert "late funds: 0.01 arrived, 0.00 returned to the buyer, 0.01 returning" in report
    env.drain(deal_id)
    assert balance(ledger.late_funds(deal_id)) == 0
    assert balance(ledger.CLEARING) == 0
    assert env.webhook(headers, body)["http"] == 200  # the same webhook again
    env.drain(deal_id)
    assert env.call("GET", f"/deals/{deal_id}", token=buyer)["receipt"]["endedBy"] == "FundingExpired"
    assert sorted(tx.reason for tx in env.store.ledger(deal_id)) == ["LATE_FUNDS", "LATE_REFUND"]
    assert "late funds: 0.01 arrived, 0.01 returned to the buyer, 0.00 returning" in "\n".join(ops_lines(env, deal_id))


def ops_lines(env: Env, deal_id: str) -> list[str]:
    lines: list[str] = []
    assert ops.main([deal_id], env.store, lines.append) == 0
    return lines


def test_slice_cancel_with_nothing_paid_then_a_payment_goes_back(env: Env) -> None:
    deal_id, seller, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.call("POST", f"/deals/{deal_id}/cancel", {}, seller)["status"] == "CANCELLED"
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body) == {"http": 200, "result": "LateFundsRecorded"}
    env.drain(deal_id)
    balances = ledger.balances(env.store.ledger(deal_id))
    assert balances[ledger.late_funds(deal_id)] == ZERO and balances[ledger.CLEARING] == ZERO


def test_slice_cancel_after_funding_is_refused(env: Env) -> None:
    deal_id, seller, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "Funded"
    refused = env.call("POST", f"/deals/{deal_id}/cancel", {}, seller)
    assert refused["http"] == 409 and refused["error"] == "NOT_ACCEPTED_IN_STATE"
