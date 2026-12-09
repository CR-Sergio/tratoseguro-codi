"""A dispute on moto DynamoDB and the pey fake, through service.apply, the timers Lambda and the party routes."""

import json
from typing import Any, cast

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
from trato.handlers import timers, wiring
from trato.service import Applied, apply

OPEN = OpenDispute("Entregué el teléfono", ("a" * 64,))


@pytest.fixture(autouse=True)
def a_mediator_is_listed(env: Env) -> None:
    """The party route answers DISPUTES_OFF while the allowlist is empty."""
    wiring.get().mediators = {"m" * 22: frozenset({"c" * 22})}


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


def photo(n: int) -> str:
    return wiring.get().photos.put_pending(b"\xff\xd8\xff" + bytes([n]))


def funded_with_tokens(env: Env) -> tuple[str, str, str, str]:
    deal_id, seller, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "Funded"
    env.drain(deal_id)
    return deal_id, seller, buyer, qr


def file(
    env: Env, deal_id: str, kind: str, token: str, statement: str, photos: list[str] | None = None
) -> dict[str, Any]:
    return env.call("POST", f"/deals/{deal_id}/{kind}", {"statement": statement, "photos": photos or []}, token)


def test_parties_open_and_answer_and_a_stranger_sees_nothing(env: Env) -> None:
    deal_id, seller, buyer, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    sha = photo(1)
    r = file(env, deal_id, "dispute", seller, "Entregué el teléfono", [sha])
    assert r["http"] == 200 and r["state"] == "Disputed" and r["status"] == "DISPUTED"
    assert r["dispute"]["left"] == 2 and r["dispute"]["entries"][0]["photos"][0]["sha256"] == sha
    assert sha not in cast("Any", wiring.get().photos).pending
    env.clock[0] += 1
    r = file(env, deal_id, "evidence", buyer, "No llegó")
    assert r["http"] == 200 and [e["by"] for e in r["dispute"]["entries"]] == ["SELLER", "BUYER"]
    for token in (seller, buyer):
        v = env.call("GET", f"/deals/{deal_id}", token=token)
        assert len(v["dispute"]["entries"]) == 2 and v["dispute"]["decideBy"] > v["dispute"]["answerBy"]
    assert "dispute" not in env.call("GET", f"/deals/{deal_id}")


def test_the_two_routes_reject_each_mistake(env: Env) -> None:
    deal_id, seller, buyer, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    assert file(env, deal_id, "dispute", seller, "")["error"] == "EVIDENCE_INVALID"
    assert file(env, deal_id, "dispute", seller, "x" * 1001)["error"] == "EVIDENCE_INVALID"
    assert file(env, deal_id, "dispute", seller, "x" * 1000, [photo(i) for i in range(5)])["http"] == 400
    five = [photo(i) for i in range(5)]
    assert file(env, deal_id, "dispute", seller, "ok", five)["error"] == "EVIDENCE_INVALID"
    assert file(env, deal_id, "dispute", seller, "ok", ["b" * 64])["error"] == "PHOTO_UNKNOWN"
    assert file(env, deal_id, "dispute", seller, "ok", [photo(1), photo(1)])["error"] == "EVIDENCE_INVALID"
    assert file(env, deal_id, "dispute", buyer, "ok")["error"] == "WRONG_ACTOR"
    assert file(env, deal_id, "evidence", seller, "ok")["error"] == "NOT_ACCEPTED_IN_STATE"
    assert file(env, deal_id, "dispute", "", "ok")["http"] == 401
    assert file(env, deal_id, "dispute", seller, "uno")["http"] == 200
    assert file(env, deal_id, "dispute", seller, "otro")["error"] in ("NOT_ACCEPTED_IN_STATE", "DUPLICATE_FACT")
    assert file(env, deal_id, "evidence", seller, "dos")["http"] == 200
    assert file(env, deal_id, "evidence", seller, "tres")["http"] == 200
    assert file(env, deal_id, "evidence", seller, "cuatro")["error"] == "EVIDENCE_LIMIT"
    env.clock[0] += 100 * 3_600_000
    assert file(env, deal_id, "evidence", buyer, "tarde")["error"] == "DISPUTE_OVER"


def test_the_meetup_deadline_and_old_policies_close_the_route(env: Env) -> None:
    deal_id, seller, _, _ = funded_with_tokens(env)
    env.clock[0] += 100 * 3_600_000
    assert file(env, deal_id, "dispute", seller, "tarde")["error"] == "MEETUP_OVER"


def test_an_entry_after_the_ruling_gets_409_and_the_receipt_says_how_it_ended(env: Env) -> None:
    deal_id, seller, buyer, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    file(env, deal_id, "dispute", seller, "Entregué")
    file(env, deal_id, "evidence", buyer, "No llegó")
    r = apply(env.store, deal_id, Rule("RELEASE", "acct-m-secret", "Entrega probada"), "MEDIATOR", env.clock[0] + 1)
    assert isinstance(r, Applied)
    env.drain(deal_id)
    assert file(env, deal_id, "evidence", buyer, "otra")["http"] == 409
    for token in (seller, buyer):
        v = env.call("GET", f"/deals/{deal_id}", token=token)
        assert (
            v["settlement"]["ruling"]["outcome"] == "RELEASE" and v["settlement"]["ruling"]["note"] == "Entrega probada"
        )
        assert "acct-m-secret" not in json.dumps(v)
        section = v["receipt"]["dispute"]
        assert section["endedBy"] == "RULING" and section["entries"] == {"SELLER": 1, "BUYER": 1}
        assert section["ruling"]["outcome"] == "RELEASE" and section["openedAt"] > 0
    assert "dispute" not in env.call("GET", f"/deals/{deal_id}").get("receipt", {})
    assert "acct-m-secret" not in json.dumps(env.call("GET", f"/deals/{deal_id}"))


def test_the_receipt_after_a_lapse_and_after_the_pass(env: Env) -> None:
    deal_id, seller, buyer, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    file(env, deal_id, "dispute", seller, "Entregué")
    loaded = env.store.load(deal_id)
    assert loaded and isinstance(loaded[0].state, Disputed)
    env.clock[0] = loaded[0].state.decide_by
    assert timers.handler({"timer": "DISPUTE", "dealId": deal_id}) == {"result": "Applied"}
    env.drain(deal_id)
    section = env.call("GET", f"/deals/{deal_id}", token=buyer)["receipt"]["dispute"]
    assert section["endedBy"] == "LAPSED" and "ruling" not in section

    other, seller2, buyer2, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    file(env, other, "dispute", seller2, "Entregué")
    pass_token = env.call("POST", f"/deals/{other}/handover-pass", {}, buyer2)["pass"]
    assert env.call("POST", f"/deals/{other}/handover", {"pass": pass_token}, seller2)["state"] == "Settling"
    env.drain(other)
    section = env.call("GET", f"/deals/{other}", token=seller2)["receipt"]["dispute"]
    assert section["endedBy"] == "HANDOVER" and section["entries"] == {"SELLER": 1, "BUYER": 0}


def test_a_payment_during_the_dispute_through_the_api_goes_back(env: Env) -> None:
    deal_id, seller, buyer, qr = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    file(env, deal_id, "dispute", seller, "Entregué")
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200
    env.drain(deal_id)
    assert env.call("GET", f"/deals/{deal_id}", token=buyer)["state"] == "Disputed"
    apply(env.store, deal_id, Rule("REFUND", "acct-m", "Sin prueba"), "MEDIATOR", env.clock[0] + 1)
    env.drain(deal_id)
    assert env.call("GET", f"/deals/{deal_id}", token=buyer)["state"] == "Closed"


def test_the_ops_report_shows_the_dispute_and_the_mediator(env: Env) -> None:
    from trato import ops

    deal_id, seller, _, _ = funded_with_tokens(env)
    env.clock[0] += 3_600_000
    file(env, deal_id, "dispute", seller, "Entregué")
    apply(env.store, deal_id, Rule("REFUND", "acct-m-ops", "Sin prueba"), "MEDIATOR", env.clock[0] + 1)
    text = "\n".join(ops.report(env.store, deal_id))
    assert "dispute: 1 entries" in text and "RE" in text and "acct-m-ops" in text
