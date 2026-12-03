"""A QR paid with more than the deal amount: the hold takes exactly what is due, the excess is
LATE_FUNDS (a liability a human settles), and the seller is released only the deal amount."""

from builders import DEAL_ID, step
from test_transition import charged

from trato.domain import ledger
from trato.domain.model import (
    Changed,
    ChargeSettled,
    ConfirmHandover,
    Deal,
    FundedInPerson,
    IssueHandoverPass,
    LedgerPost,
    Notify,
    Settling,
)
from trato.domain.money import ZERO, Mxn, parse_mxn
from trato.domain.transition import pass_hash

DUE = parse_mxn("1500.00")  # builders.new_deal()


def pay(deal: Deal, tx: str, amount: str) -> tuple[Deal, Changed]:
    d, r = step(deal, ChargeSettled(tx, "qr1", parse_mxn(amount)), "SYSTEM")
    assert isinstance(r, Changed)
    return d, r


def balances(r: Changed) -> dict[str, Mxn]:
    return ledger.balances(e.tx for e in r.effects if isinstance(e, LedgerPost))


def test_overpayment_funds_the_due_amount_and_ledgers_the_excess() -> None:
    d, r = pay(charged(), "tx1", "1600.00")
    assert isinstance(d.state, FundedInPerson) and d.state.funded == DUE
    bal = balances(r)
    assert bal[ledger.hold(DEAL_ID)] == -DUE
    assert bal[ledger.late_funds(DEAL_ID)] == -parse_mxn("100.00")
    assert bal[ledger.CLEARING] == parse_mxn("1600.00")
    assert Notify("BUYER", "LATE_FUNDS") in r.effects


def test_partial_then_overpayment_caps_at_due() -> None:
    d, _ = pay(charged(), "tx1", "1000.00")
    d, r = pay(d, "tx2", "1000.00")
    assert isinstance(d.state, FundedInPerson) and d.state.funded == DUE
    assert balances(r)[ledger.hold(DEAL_ID)] == -parse_mxn("500.00")
    assert balances(r)[ledger.late_funds(DEAL_ID)] == -parse_mxn("500.00")


def test_exact_payment_posts_no_late_funds() -> None:
    _, r = pay(charged(), "tx1", "1500.00")
    assert ledger.late_funds(DEAL_ID) not in balances(r)
    assert Notify("BUYER", "LATE_FUNDS") not in r.effects


def test_seller_is_released_only_the_deal_amount() -> None:
    d, _ = pay(charged(), "tx1", "1600.00")
    d, _ = step(d, IssueHandoverPass(pass_hash("p")), "BUYER")
    d, _ = step(d, ConfirmHandover("p"), "SELLER")
    assert isinstance(d.state, Settling)
    assert d.state.settlement.to_seller == DUE and d.state.settlement.fee == ZERO
