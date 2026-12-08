"""A dispute on moto DynamoDB and the pey fake, through service.apply and the timers Lambda (no HTTP routes yet)."""

import pytest
from conftest import Env
from test_slice import sign_both

from trato.adapters.store import VersionConflict
from trato.domain import ledger
from trato.domain.model import (
    AddEvidence,
    Changed,
    Closed,
    Ctx,
    Disputed,
    FileEvidence,
    FundedInPerson,
    IndexDispute,
    IssueHandoverPass,
    NoOp,
    OpenDispute,
    Rule,
    Settling,
    TimerFired,
)
from trato.domain.money import ZERO
from trato.domain.settle import pass_hash
from trato.domain.transition import transition
from trato.handlers import timers
from trato.service import Applied, apply

OPEN = OpenDispute("Entregué el teléfono", ("a" * 64,))


def funded_deal(env: Env) -> tuple[str, str]:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "Funded"
    env.drain(deal_id)
    return deal_id, qr


def open_dispute(env: Env, deal_id: str) -> Disputed:
    env.clock[0] += 3_600_000
    r = apply(env.store, deal_id, OPEN, "SELLER", env.clock[0])
    assert isinstance(r, Applied) and isinstance(r.deal.state, Disputed)
    env.drain(deal_id)
    return r.deal.state


def state(env: Env, deal_id: str) -> object:
    loaded = env.store.load(deal_id)
    assert loaded is not None
    return loaded[0].state


def test_the_case_file_and_the_index_commit_with_the_state(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    s = open_dispute(env, deal_id)
    assert env.store.case_file(deal_id) == [
        {"by": "SELLER", "statement": OPEN.statement, "photos": OPEN.photos, "at": env.clock[0]}
    ]
    assert env.store.disputes() == [deal_id]
    assert s.decide_by in [at for at, _, t in env.scheduler.scheduled.values() if t == "DISPUTE"]
    r = apply(env.store, deal_id, AddEvidence("No ha respondido", ()), "BUYER", env.clock[0] + 1)
    assert isinstance(r, Applied)
    assert [e["by"] for e in env.store.case_file(deal_id)] == ["SELLER", "BUYER"]


def test_a_lost_race_writes_no_case_entry_and_no_index(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    before = env.store.load(deal_id)
    assert before is not None
    deal = before[0]
    env.clock[0] += 3_600_000
    changed = transition(deal, OPEN, Ctx(env.clock[0], "SELLER"))
    assert isinstance(changed, Changed)
    assert any(isinstance(e, FileEvidence) for e in changed.effects)
    assert any(isinstance(e, IndexDispute) for e in changed.effects)
    env.store.commit(deal, changed, "OpenDispute", "SELLER", env.clock[0], ())
    with pytest.raises(VersionConflict):
        env.store.commit(deal, changed, "OpenDispute", "SELLER", env.clock[0], ())
    assert len(env.store.case_file(deal_id)) == 1 and env.store.disputes() == [deal_id]


def test_an_opening_that_loses_to_a_different_change_writes_no_case_entry_and_no_index(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    loaded = env.store.load(deal_id)
    assert loaded is not None
    deal = loaded[0]
    env.clock[0] += 3_600_000
    opening = transition(deal, OPEN, Ctx(env.clock[0], "SELLER"))
    other = transition(deal, IssueHandoverPass(pass_hash("p")), Ctx(env.clock[0], "BUYER"))
    assert isinstance(opening, Changed) and isinstance(other, Changed)
    env.store.commit(deal, other, "IssueHandoverPass", "BUYER", env.clock[0], ())
    with pytest.raises(VersionConflict):
        env.store.commit(deal, opening, "OpenDispute", "SELLER", env.clock[0], ())
    assert isinstance(state(env, deal_id), FundedInPerson)
    assert env.store.case_file(deal_id) == []
    assert env.store.disputes() == []


def test_disputes_lists_the_newest_first(env: Env) -> None:
    first, _ = funded_deal(env)
    second, _ = funded_deal(env)
    for deal_id in (first, second):
        open_dispute(env, deal_id)
    assert env.store.disputes() == [second, first]


def test_the_dispute_timer_lapses_into_a_refund_through_the_timers_lambda(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    s = open_dispute(env, deal_id)
    env.clock[0] = s.decide_by - 1
    assert timers.handler({"timer": "DISPUTE", "dealId": deal_id}) == {"result": "NoOp"}
    assert isinstance(state(env, deal_id), Disputed)
    env.clock[0] = s.decide_by
    assert timers.handler({"timer": "DISPUTE", "dealId": deal_id}) == {"result": "Applied"}
    s2 = state(env, deal_id)
    assert isinstance(s2, Settling) and s2.settlement.reason == "DISPUTE_LAPSED"
    env.drain(deal_id)
    final = env.call("GET", f"/deals/{deal_id}")
    assert final["status"] == "REFUNDED" and final["state"] == "Closed"
    txs = env.store.ledger(deal_id)
    assert [tx.reason for tx in txs] == ["FUNDING", "DISPUTE_LAPSED", "PAYOUT"]
    bal = ledger.balances(txs)
    assert bal[ledger.hold(deal_id)] == ZERO and bal[ledger.CLEARING] == ZERO


def test_the_meetup_timer_does_not_refund_a_disputed_deal(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    s = open_dispute(env, deal_id)
    env.clock[0] = s.decide_by - 1
    assert timers.handler({"timer": "MEETUP", "dealId": deal_id}) == {"result": "NoOp"}
    assert isinstance(state(env, deal_id), Disputed)


def test_a_ruling_ends_in_closed_with_its_ruling(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    open_dispute(env, deal_id)
    assert isinstance(apply(env.store, deal_id, AddEvidence("Nunca llegó", ()), "BUYER", env.clock[0]), Applied)
    r = apply(env.store, deal_id, Rule("REFUND", "acct-m", "Sin prueba"), "MEDIATOR", env.clock[0] + 1)
    assert isinstance(r, Applied) and r.event == "DisputeRuled"
    env.drain(deal_id)
    s = state(env, deal_id)
    assert isinstance(s, Closed) and s.settlement.ruling is not None and s.settlement.ruling.note == "Sin prueba"
    assert "DisputeOpened" in env.store.events(deal_id) and "DisputeRuled" in env.store.events(deal_id)
    assert [tx.reason for tx in env.store.ledger(deal_id)][-2:] == ["DISPUTE_RULING", "PAYOUT"]


def test_a_payment_during_the_dispute_goes_back_and_the_dispute_still_resolves(env: Env) -> None:
    deal_id, qr = funded_deal(env)
    open_dispute(env, deal_id)
    result = env.webhook(*env.pey.pay(qr, env.now_s()))
    assert result["http"] == 200
    s = state(env, deal_id)
    assert isinstance(s, Disputed) and len(s.refunding) == 1
    env.drain(deal_id)  # the late refund pays out and confirms
    s = state(env, deal_id)
    assert isinstance(s, Disputed) and s.refunding == ()
    r = apply(
        env.store, deal_id, Rule("RELEASE", "acct-m", "Entrega probada"), "MEDIATOR", env.clock[0] + 25 * 3_600_000
    )
    assert isinstance(r, Applied)
    env.drain(deal_id)
    assert isinstance(state(env, deal_id), Closed)
    bal = ledger.balances(env.store.ledger(deal_id))
    assert bal[ledger.late_funds(deal_id)] == ZERO and bal[ledger.hold(deal_id)] == ZERO
    assert bal[ledger.CLEARING] == ZERO


def test_a_ruling_and_the_dispute_timer_on_one_version_end_in_one_settlement(env: Env) -> None:
    deal_id, _ = funded_deal(env)
    s = open_dispute(env, deal_id)
    now = s.decide_by - 1
    loaded = env.store.load(deal_id)
    assert loaded is not None
    deal = loaded[0]
    ruling = transition(deal, Rule("REFUND", "acct-m", "ok"), Ctx(now, "MEDIATOR"))
    lapse = transition(deal, TimerFired("DISPUTE"), Ctx(s.decide_by, "SYSTEM"))
    assert isinstance(ruling, Changed) and isinstance(lapse, Changed)
    env.store.commit(deal, ruling, "Rule", "MEDIATOR", now, ())
    with pytest.raises(VersionConflict):
        env.store.commit(deal, lapse, "TimerFired", "SYSTEM", s.decide_by, ())
    env.clock[0] = s.decide_by
    assert apply(env.store, deal_id, TimerFired("DISPUTE"), "SYSTEM", s.decide_by) == NoOp("STALE_TIMER")
    reasons = [tx.reason for tx in env.store.ledger(deal_id)]
    assert reasons.count("DISPUTE_RULING") + reasons.count("DISPUTE_LAPSED") == 1
