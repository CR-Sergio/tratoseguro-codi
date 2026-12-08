from dataclasses import replace

from builders import T0, step
from conftest import Env
from test_slice import sign_both
from test_transition import HOUR, charged, funded

from trato.domain import ledger
from trato.domain.model import (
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
    TimerFired,
)
from trato.domain.money import ZERO, parse_mxn
from trato.domain.transition import pass_hash

LATE = ChargeSettled("tx2", "qr1", parse_mxn("1500.00"))


def closed() -> Deal:
    d, _ = step(funded(), IssueHandoverPass(pass_hash("p")), "BUYER")
    d, r = step(d, ConfirmHandover("p"), "SELLER")
    assert isinstance(r, Changed)
    [payout] = [e for e in r.effects if isinstance(e, RequestPayout)]
    d, _ = step(d, PayoutConfirmed(payout.leg.payout_id), "SYSTEM")
    assert isinstance(d.state, Closed)
    return d


def expired() -> Deal:
    d, r = step(charged(), TimerFired("FUNDING"), "SYSTEM", T0 + 99 * HOUR)
    assert isinstance(d.state, Expired), r
    return d


def check_late(d: Deal) -> Deal:
    d2, r = step(d, LATE, "SYSTEM")
    assert isinstance(r, Changed) and r.event == "LateFundsRecorded"
    leg = PayoutLeg(f"{d.id}:LATE:tx2", "BUYER", parse_mxn("1500.00"))
    assert d2.state == replace(d.state, credited=(*d.state.credited, "tx2"), refunding=(*d.state.refunding, leg))  # type: ignore[type-var]
    [post] = [e for e in r.effects if isinstance(e, LedgerPost)]
    assert post.tx.reason == "LATE_FUNDS"
    assert sum(e.amount.centavos for e in post.tx.entries) == 0
    assert {e.account: e.amount for e in post.tx.entries} == {
        ledger.CLEARING: parse_mxn("1500.00"),
        ledger.late_funds(d.id): parse_mxn("-1500.00"),
    }
    assert Notify("BUYER", "LATE_FUNDS") in r.effects
    assert [e.leg for e in r.effects if isinstance(e, RequestPayout)] == [leg]
    _, again = step(d2, LATE, "SYSTEM")
    assert again == NoOp("DUPLICATE_FACT")
    return d2


def test_late_payment_on_funded_deal_is_recorded_and_refunded() -> None:
    d = funded()
    d2 = check_late(d)
    assert isinstance(d.state, FundedInPerson) and isinstance(d2.state, FundedInPerson)
    assert d2.state.funded == d.state.funded


def test_late_payment_on_closed_deal_is_recorded() -> None:
    check_late(closed())


def test_late_payment_on_expired_deal_is_recorded() -> None:
    check_late(expired())


def test_late_payment_without_positive_amount_is_rejected() -> None:
    _, r = step(funded(), ChargeSettled("tx2", "qr1", ZERO), "SYSTEM")
    assert isinstance(r, Rejected) and r.code == "UNKNOWN_CHARGE"


def test_slice_second_payment_is_on_the_ledger_and_deal_still_closes(env: Env) -> None:
    deal_id, seller, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "Funded"
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body) == {"http": 200, "result": "LateFundsRecorded"}
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "FUNDED"
    txs = env.store.ledger(deal_id)
    assert sorted(tx.reason for tx in txs) == ["FUNDING", "LATE_FUNDS"]

    def balance(account: str) -> int:
        return sum(e.amount.centavos for tx in env.store.ledger(deal_id) for e in tx.entries if e.account == account)

    assert balance(ledger.late_funds(deal_id)) == -1
    assert env.webhook(headers, body)["http"] == 200  # same webhook again
    assert len(env.store.ledger(deal_id)) == 2

    token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    assert env.call("POST", f"/deals/{deal_id}/handover", {"pass": token}, seller)["state"] == "Settling"
    env.drain(deal_id)
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "RELEASED"
    assert balance(ledger.hold(deal_id)) == 0
    assert balance(ledger.late_funds(deal_id)) == 0  # the late payment went back to the buyer
    assert sorted(tx.reason for tx in env.store.ledger(deal_id)) == [
        "FUNDING",
        "HANDOVER_CONFIRMED",
        "LATE_FUNDS",
        "LATE_REFUND",
        "PAYOUT",
    ]
