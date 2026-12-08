"""Random runs from a funded deal with the dispute inputs and the MEDIATOR actor (docs/design/disputes.md).
test_properties.py never reaches Disputed and hard-codes its settlement reasons, so these runs cover both."""

from typing import get_args

from builders import DEAL_ID
from hypothesis import event, given
from hypothesis import strategies as st
from test_transition import funded

from trato.domain import ledger
from trato.domain.edges import TRANSITION_EDGES
from trato.domain.ledger import LedgerTx
from trato.domain.model import (
    Actor,
    AddEvidence,
    Cancel,
    Changed,
    ChargeSettled,
    Closed,
    ConfirmHandover,
    Ctx,
    Deal,
    DealInput,
    Disputed,
    FundedInPerson,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    OpenDispute,
    PayoutConfirmed,
    PayoutLeg,
    Rejected,
    Rule,
    SettlementReason,
    Settling,
    Sign,
    TimerFired,
)
from trato.domain.money import ZERO, Mxn
from trato.domain.settle import pass_hash
from trato.domain.transition import transition

HOUR = 3_600_000
ACTORS: list[Actor] = ["BUYER", "SELLER", "SYSTEM", "MEDIATOR"]
SETTLE_REASONS: frozenset[str] = frozenset(get_args(SettlementReason))
Move = tuple[DealInput, Actor | None]  # None: any actor


def legs(s: object) -> tuple[PayoutLeg, ...]:
    if isinstance(s, Settling):
        return (*s.pending, *s.refunding)
    if isinstance(s, FundedInPerson | Disputed | Closed):
        return s.refunding
    return ()


def confirm(leg: PayoutLeg) -> Move:
    return PayoutConfirmed(leg.payout_id), "SYSTEM"


def progress(deal: Deal, n: int) -> list[Move]:
    s = deal.state
    moves: list[Move] = [(ChargeSettled(f"late{n}", "qr1", Mxn(70_000)), "SYSTEM")]
    moves += [confirm(leg) for leg in legs(s)]
    if isinstance(s, FundedInPerson | Disputed):
        moves += [
            (IssueHandoverPass(pass_hash("p")), "BUYER"),
            (ConfirmHandover("p"), "SELLER"),
            (TimerFired("MEETUP"), "SYSTEM"),
        ]
    if isinstance(s, FundedInPerson):
        moves.append((OpenDispute(f"s{n % 2}", ("a" * 64,)), "SELLER"))
    if isinstance(s, Disputed):
        moves += [
            (AddEvidence(f"e{n % 3}", ()), "BUYER"),
            (AddEvidence(f"e{n % 3}", ()), "SELLER"),
            (Rule("RELEASE", "m", "n"), "MEDIATOR"),
            (Rule("REFUND", "m", "n"), "MEDIATOR"),
            (TimerFired("DISPUTE"), "SYSTEM"),
        ]
    return moves


NOISE: list[Move] = [
    (OpenDispute("x", ()), None),
    (AddEvidence("x", ()), None),
    (Rule("RELEASE", "m", "n"), None),
    (Rule("REFUND", "m", "n"), None),
    (TimerFired("DISPUTE"), None),
    (TimerFired("MEETUP"), None),
    (Cancel(), None),
    (Sign("0" * 64), None),
    (ConfirmHandover("p"), None),
    (IssueHandoverPass(pass_hash("p")), None),
    (ChargeSettled("tx1", "qr1", Mxn(150_000)), None),
]


@given(st.data())
def test_random_disputes_keep_every_invariant(data: st.DataObject) -> None:
    deal = funded()
    assert isinstance(deal.state, FundedInPerson)
    amount = deal.state.funded
    now = deal.created_at
    posted: list[LedgerTx] = [ledger.post("FUNDING", ledger.CLEARING, [(ledger.hold(DEAL_ID), amount)])]
    closed_seen = False
    applied_tx: set[str] = set(deal.state.credited)
    for n in range(data.draw(st.integers(5, 40))):
        pool = NOISE if data.draw(st.integers(0, 9)) < 3 else progress(deal, n)
        inp, fixed = data.draw(st.sampled_from(pool))
        actor = fixed or data.draw(st.sampled_from(ACTORS))
        now += data.draw(st.sampled_from([0, 1, HOUR, HOUR, 30 * HOUR, 100 * HOUR]))
        before = deal.state
        result = transition(deal, inp, Ctx(now, actor))
        assert isinstance(result, Changed | NoOp | Rejected)
        if not isinstance(result, Changed):
            continue
        edge = (type(before).__name__, type(inp).__name__, type(result.next).__name__)
        assert edge in TRANSITION_EDGES, f"undeclared edge {edge}"
        assert not closed_seen or isinstance(result.next, Closed), "Closed is absorbing"
        if isinstance(inp, ChargeSettled):
            assert inp.transaction_id not in applied_tx, f"transaction {inp.transaction_id} changed the deal twice"
            applied_tx.add(inp.transaction_id)
        if isinstance(before, Disputed) and isinstance(result.next, Settling):
            by_ruling = isinstance(inp, Rule) and actor == "MEDIATOR" and now < before.decide_by
            by_lapse = isinstance(inp, TimerFired) and inp.timer == "DISPUTE" and now >= before.decide_by
            by_pass = isinstance(inp, ConfirmHandover) and actor == "SELLER"
            assert by_ruling or by_lapse or by_pass, f"Disputed settled by {inp} from {actor} at {now}"
            reason = result.next.settlement.reason
            assert reason == ("DISPUTE_RULING" if by_ruling else "DISPUTE_LAPSED" if by_lapse else "HANDOVER_CONFIRMED")
        if isinstance(result.next, Settling) and result.next.settlement.reason == "DISPUTE_RULING":
            assert result.next.settlement.ruling is not None, "a ruling settlement carries its ruling"
        assert not (isinstance(before, FundedInPerson) and isinstance(inp, OpenDispute) and actor != "SELLER")
        posted += [e.tx for e in result.effects if isinstance(e, LedgerPost)]
        deal = Deal(deal.id, deal.version + 1, deal.created_at, deal.terms, deal.policy, result.next)
        if not isinstance(inp, IssueHandoverPass):
            assert not isinstance(transition(deal, inp, Ctx(now, actor)), Changed), f"{inp} applied twice"
        if isinstance(deal.state, Disputed):
            held = ledger.balances(posted).get(ledger.hold(DEAL_ID), ZERO)
            assert -held == deal.terms.amount == deal.state.funded, "the hold equals the deal amount in a dispute"
        closed_seen = isinstance(deal.state, Closed)

    event(f"final state {type(deal.state).__name__}")
    if isinstance(deal.state, Closed | Settling):
        event(f"settled by {deal.state.settlement.reason}")
    assert all(ledger.tx_sum(tx) == ZERO for tx in posted)
    for reason in SETTLE_REASONS:
        assert sum(tx.reason == reason for tx in posted) <= 1, f"{reason} settled twice"
    assert sum(tx.reason in SETTLE_REASONS for tx in posted) <= 1, "one settlement per hold"
    bal = ledger.balances(posted)
    held = bal.get(ledger.hold(DEAL_ID), ZERO)
    assert held <= ZERO, "the hold never pays out more than it received"
    if isinstance(deal.state, Closed):
        s = deal.state.settlement
        assert s.to_seller + s.to_buyer + s.fee == amount
        assert held == ZERO
        assert (s.reason == "DISPUTE_RULING") == (s.ruling is not None)

    while pending := legs(deal.state):
        result = transition(deal, PayoutConfirmed(pending[0].payout_id), Ctx(now, "SYSTEM"))
        assert isinstance(result, Changed), "a pending payout leg can always be confirmed"
        posted += [e.tx for e in result.effects if isinstance(e, LedgerPost)]
        deal = Deal(deal.id, deal.version + 1, deal.created_at, deal.terms, deal.policy, result.next)
    drained = ledger.balances(posted)
    assert all(v == ZERO for k, v in drained.items() if k.startswith("liability:late_funds:"))
    if isinstance(deal.state, Closed):
        assert all(v == ZERO for k, v in drained.items() if k.startswith("liability:payable:"))
