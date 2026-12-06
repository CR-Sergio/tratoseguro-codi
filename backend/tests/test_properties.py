"""Properties over random input sequences (design doc §Properties 1-6), checked against the ledger."""

from builders import DEAL_ID, T0, new_deal
from hypothesis import event, given
from hypothesis import strategies as st

from trato.domain import ledger
from trato.domain.edges import TRANSITION_EDGES
from trato.domain.ledger import LedgerTx
from trato.domain.model import (
    Actor,
    AwaitingFunds,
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
    FundedInPerson,
    IssueHandoverPass,
    LedgerPost,
    NoOp,
    PartiallySigned,
    PayoutConfirmed,
    Propose,
    Proposed,
    Rejected,
    Settling,
    Sign,
    TimerFired,
)
from trato.domain.money import ZERO, Mxn
from trato.domain.transition import pass_hash, transition

ACTORS: list[Actor] = ["BUYER", "SELLER", "SYSTEM"]
SETTLE_REASONS = {"HANDOVER_CONFIRMED", "FUNDING_LAPSED_PARTIAL", "MEETUP_DEADLINE_MISSED"}


Move = tuple[DealInput, Actor | None]  # None: any actor


def progress(deal: Deal, n: int) -> list[Move]:
    """Inputs that move this deal forward, from the right actor."""
    s = deal.state
    match s:
        case Proposed() | PartiallySigned():
            return [
                (Sign(s.terms_hash), "BUYER"),
                (Sign(s.terms_hash), "SELLER"),
                (Cancel(), "BUYER"),
                (Cancel(), "SELLER"),
            ]
        case AwaitingFunds():
            return [
                (ChargeIssued(Charge("qr1", "codi://qr1", T0), None), "SYSTEM"),
                (ChargeSettled(f"tx{n}", "qr1", s.due - s.received), "SYSTEM"),
                (ChargeSettled(f"tx{n}", "qr1", Mxn(10_000)), "SYSTEM"),
                (ChargeSettled(f"tx{n}", "qr1", s.due - s.received + Mxn(500)), "SYSTEM"),  # overpaid QR
            ]
        case FundedInPerson():
            return [(IssueHandoverPass(pass_hash("p")), "BUYER"), (ConfirmHandover("p"), "SELLER")]
        case Settling():
            return [(PayoutConfirmed(leg.payout_id), "SYSTEM") for leg in s.pending]
        case _:
            return [(Propose(), "SELLER")]


NOISE: list[Move] = [
    (Propose(), None),
    (Cancel(), None),
    (Sign("0" * 64), None),
    (TimerFired("PROPOSAL"), None),
    (TimerFired("FUNDING"), None),
    (TimerFired("MEETUP"), None),
    (ChargeSettled("tx1", "qr1", Mxn(150_000)), None),
    (ChargeSettled("tx7", "qr-other", Mxn(150_000)), None),
    (ChargeIssued(Charge("qr2", "codi://qr2", T0), None), None),
    (IssueHandoverPass(pass_hash("p")), None),
    (ConfirmHandover("p"), None),
    (ConfirmHandover("nope"), None),
    (PayoutConfirmed(f"{DEAL_ID}:HANDOVER_CONFIRMED:SELLER"), None),
]


@given(st.data())
def test_random_runs_keep_every_invariant(data: st.DataObject) -> None:
    deal, now = new_deal(), T0
    posted: list[LedgerTx] = []
    closed_seen = False
    for n in range(data.draw(st.integers(5, 40))):
        pool = NOISE if data.draw(st.integers(0, 9)) < 3 else progress(deal, n)
        inp, fixed_actor = data.draw(st.sampled_from(pool))
        actor = fixed_actor or data.draw(st.sampled_from(ACTORS))
        now += data.draw(st.sampled_from([0, 1, 3_600_000, 3_600_000, 100 * 3_600_000]))
        before = deal.state
        result = transition(deal, inp, Ctx(now, actor))  # 1. never raises
        assert isinstance(result, Changed | NoOp | Rejected)
        if not isinstance(result, Changed):
            continue
        edge = (type(before).__name__, type(inp).__name__, type(result.next).__name__)
        assert edge in TRANSITION_EDGES, f"undeclared edge {edge}"  # edges as data
        assert not closed_seen or isinstance(result.next, Closed), "Closed is absorbing"  # 2.
        posted += [e.tx for e in result.effects if isinstance(e, LedgerPost)]
        deal = Deal(deal.id, deal.version + 1, deal.created_at, deal.terms, deal.policy, result.next)
        if not isinstance(inp, IssueHandoverPass):  # 6. re-delivering the same fact changes nothing
            assert not isinstance(transition(deal, inp, Ctx(now, actor)), Changed), f"{inp} applied twice"
        closed_seen = isinstance(deal.state, Closed)

    event(f"final state {type(deal.state).__name__}")
    assert all(ledger.tx_sum(tx) == ZERO for tx in posted)  # every transaction balances
    assert sum(tx.reason in SETTLE_REASONS for tx in posted) <= 1  # 3. one settlement per hold
    bal = ledger.balances(posted)
    held = bal.get(ledger.hold(DEAL_ID), ZERO)
    assert held <= ZERO, "the hold never pays out more than it received"
    if isinstance(deal.state, Closed):  # 4. settlement sums to what was funded, every peso assigned
        st_ = deal.state.settlement
        funded = -sum((tx.entries[1].amount for tx in posted if tx.reason == "FUNDING"), ZERO)
        assert st_.to_seller + st_.to_buyer + st_.fee == funded
        assert held == ZERO
        late = sum((v for k, v in bal.items() if k.startswith("liability:late_funds:")), ZERO)
        assert bal.get(ledger.CLEARING, ZERO) + late == st_.fee  # money in went back out, except fee and late funds
    if isinstance(deal.state, FundedInPerson):
        assert -held == deal.state.funded == deal.terms.amount, "funding is capped at the deal amount"
    assert -held <= deal.terms.amount, "the hold never holds more than the deal amount"
