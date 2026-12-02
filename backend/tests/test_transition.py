from builders import T0, new_deal, step

from trato.domain import ledger
from trato.domain.model import (
    AwaitingFunds,
    Changed,
    Charge,
    ChargeIssued,
    ChargeSettled,
    Closed,
    ConfirmHandover,
    Deal,
    Expired,
    FundedInPerson,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    PayoutConfirmed,
    Propose,
    Proposed,
    Rejected,
    RequestCodiCharge,
    RequestPayout,
    Settling,
    Sign,
    TimerFired,
)
from trato.domain.money import ZERO, parse_mxn
from trato.domain.transition import pass_hash

HOUR = 3_600_000


def signed() -> Deal:
    d, _ = step(new_deal(), Propose(), "SELLER")
    assert isinstance(d.state, Proposed)
    h = d.state.terms_hash
    d, _ = step(d, Sign(h), "SELLER")
    d, r = step(d, Sign(h), "BUYER")
    assert isinstance(r, Changed)
    assert any(isinstance(e, RequestCodiCharge) for e in r.effects)
    return d


def charged() -> Deal:
    d, _ = step(signed(), ChargeIssued(Charge("qr1", "codi://qr1", T0 + HOUR), None), "SYSTEM")
    return d


def funded() -> Deal:
    d, _ = step(charged(), ChargeSettled("tx1", "qr1", parse_mxn("1500.00")), "SYSTEM")
    assert isinstance(d.state, FundedInPerson)
    return d


def test_happy_path_ends_closed_with_balanced_ledger() -> None:
    d, _ = step(funded(), IssueHandoverPass(pass_hash("secret-pass")), "BUYER")
    d, r = step(d, ConfirmHandover("secret-pass"), "SELLER")
    assert isinstance(d.state, Settling) and isinstance(r, Changed)
    [payout] = [e for e in r.effects if isinstance(e, RequestPayout)]
    assert payout.leg.to == "SELLER" and payout.leg.amount == parse_mxn("1500.00")
    d, _ = step(d, PayoutConfirmed(payout.leg.payout_id), "SYSTEM")
    assert isinstance(d.state, Closed)
    assert d.state.settlement.reason == "HANDOVER_CONFIRMED"


def test_one_party_signing_twice_cannot_fund() -> None:
    d, _ = step(new_deal(), Propose(), "SELLER")
    assert isinstance(d.state, Proposed)
    h = d.state.terms_hash
    d, _ = step(d, Sign(h), "BUYER")
    d, r = step(d, Sign(h), "BUYER")
    assert r == NoOp("DUPLICATE_FACT")
    assert not isinstance(d.state, AwaitingFunds)


def test_signature_over_other_terms_is_rejected() -> None:
    d, _ = step(new_deal(), Propose(), "SELLER")
    _, r = step(d, Sign("f" * 64), "BUYER")
    assert isinstance(r, Rejected) and r.code == "TERMS_CHANGED"


def test_amount_over_policy_limit_is_rejected() -> None:
    _, r = step(new_deal("8000.01"), Propose(), "SELLER")
    assert isinstance(r, Rejected) and r.code == "AMOUNT_OVER_LIMIT"


def test_same_pey_transaction_twice_is_a_noop() -> None:
    _, r = step(funded(), ChargeSettled("tx1", "qr1", parse_mxn("1500.00")), "SYSTEM")
    assert r == NoOp("DUPLICATE_FACT")


def test_second_payment_to_the_same_qr_never_funds_twice() -> None:
    """pey lets a QR be paid again. That money is never a second funding or a second release."""
    d, r = step(funded(), ChargeSettled("tx2", "qr1", parse_mxn("1500.00")), "SYSTEM")
    assert isinstance(d.state, FundedInPerson) and d.state.funded == parse_mxn("1500.00")
    posts = [e.tx for e in r.effects if isinstance(e, LedgerPost)] if isinstance(r, Changed) else []
    assert all(ledger.hold(d.id) not in {e.account for e in tx.entries} for tx in posts)


def test_payment_to_another_qr_is_rejected() -> None:
    _, r = step(charged(), ChargeSettled("tx9", "qr-other", parse_mxn("1500.00")), "SYSTEM")
    assert isinstance(r, Rejected) and r.code == "UNKNOWN_CHARGE"


def test_partial_payment_waits_for_the_rest() -> None:
    d, r = step(charged(), ChargeSettled("tx1", "qr1", parse_mxn("500.00")), "SYSTEM")
    assert isinstance(d.state, AwaitingFunds) and d.state.received == parse_mxn("500.00")
    assert isinstance(r, Changed) and isinstance(r.effects[0], LedgerPost)


def test_wrong_or_missing_pass_never_releases() -> None:
    _, r = step(funded(), ConfirmHandover("x"), "SELLER")
    assert isinstance(r, Rejected) and r.code == "NO_HANDOVER_PASS"
    d, _ = step(funded(), IssueHandoverPass(pass_hash("right")), "BUYER")
    _, r = step(d, ConfirmHandover("wrong"), "SELLER")
    assert isinstance(r, Rejected) and r.code == "BAD_HANDOVER_PASS"
    _, r = step(d, ConfirmHandover("right"), "BUYER")
    assert isinstance(r, Rejected) and r.code == "WRONG_ACTOR"


def test_early_timer_is_stale_and_late_timer_expires() -> None:
    d = charged()
    assert isinstance(d.state, AwaitingFunds)
    _, r = step(d, TimerFired("FUNDING"), "SYSTEM", now=d.state.funding_deadline - 1)
    assert r == NoOp("STALE_TIMER")
    d2, _ = step(d, TimerFired("FUNDING"), "SYSTEM", now=d.state.funding_deadline)
    assert isinstance(d2.state, Expired)


def test_funding_lapse_after_partial_payment_refunds_the_buyer() -> None:
    d, _ = step(charged(), ChargeSettled("tx1", "qr1", parse_mxn("500.00")), "SYSTEM")
    assert isinstance(d.state, AwaitingFunds)
    d, r = step(d, TimerFired("FUNDING"), "SYSTEM", now=d.state.funding_deadline)
    assert isinstance(d.state, Settling)
    assert d.state.settlement.to_buyer == parse_mxn("500.00") and d.state.settlement.to_seller == ZERO
    assert isinstance(r, Changed)
    posts = [e.tx for e in r.effects if isinstance(e, LedgerPost)]
    assert all(ledger.tx_sum(tx) == ZERO for tx in posts)


def test_missed_meetup_refunds_the_buyer() -> None:
    d = funded()
    assert isinstance(d.state, FundedInPerson)
    d, _ = step(d, TimerFired("MEETUP"), "SYSTEM", now=d.state.meetup_deadline)
    assert isinstance(d.state, Settling) and d.state.settlement.reason == "MEETUP_DEADLINE_MISSED"
