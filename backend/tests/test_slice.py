"""The demo flow end to end through the Lambda handlers, on moto DynamoDB and the pey fake."""

from dataclasses import replace

import pytest
from conftest import Env

from trato.adapters.store import Duplicate, VersionConflict
from trato.domain import ledger
from trato.domain.model import Changed, Ctx, FundedInPerson, IssueHandoverPass
from trato.domain.money import ZERO, parse_mxn
from trato.domain.transition import transition


def open_deal(env: Env) -> tuple[str, str, str]:
    r = env.call("POST", "/deals", {"title": "iPhone 13 usado", "amount": "0.01"})
    assert r["http"] == 201 and r["state"] == "Proposed"
    joined = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})
    assert joined["http"] == 201
    return r["dealId"], r["sellerToken"], joined["buyerToken"]


def sign_both(env: Env) -> tuple[str, str, str]:
    deal_id, seller, buyer = open_deal(env)
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller)["state"] == "PartiallySigned"
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, buyer)["state"] == "AwaitingFunds"
    env.drain(deal_id)  # outbox: create the pey QR, schedule the funding timer
    return deal_id, seller, buyer


def test_full_slice_create_to_closed(env: Env) -> None:
    deal_id, seller, buyer = sign_both(env)
    view = env.call("GET", f"/deals/{deal_id}", token=buyer)
    assert view["status"] == "SIGNED" and view["charge"]["qrString"].startswith("codi://")
    assert env.pey.created == [{"dealId": deal_id}]
    assert any(t == "FUNDING" for _, _, t in env.scheduler.scheduled.values())

    headers, body = env.pey.pay(view["charge"]["qrId"], env.now_s())
    assert env.webhook(headers, body) == {"http": 200, "result": "Funded"}
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "FUNDED"

    pass_token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    assert env.call("POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, seller)["state"] == "Settling"
    env.drain(deal_id)  # outbox: simulated SPEI release (model C) -> PayoutConfirmed

    final = env.call("GET", f"/deals/{deal_id}")
    assert final["status"] == "RELEASED" and final["state"] == "Closed"
    assert "Ley Fintech" in final["disclaimer"]
    txs = env.store.ledger(deal_id)
    assert [tx.reason for tx in txs] == ["FUNDING", "HANDOVER_CONFIRMED", "PAYOUT"]
    assert all(ledger.tx_sum(tx) == ZERO for tx in txs)
    bal = ledger.balances(txs)
    assert bal[ledger.hold(deal_id)] == ZERO and bal[ledger.CLEARING] == ZERO
    assert env.store.events(deal_id) == [
        "Proposed", "Signed", "BothSigned", "ChargeIssued", "Funded", "PassIssued", "Settling", "Closed"
    ]  # fmt: skip


def test_redelivered_webhook_is_applied_once(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body)["result"] == "Funded"
    assert env.webhook(headers, body)["result"] == "noop DUPLICATE_FACT"
    assert [tx.reason for tx in env.store.ledger(deal_id)] == ["FUNDING"]


def test_bad_signature_is_401_and_changes_nothing(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body.replace(b"0.01", b"9.99"))["http"] == 401
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "SIGNED"


def test_webhook_amount_that_pey_does_not_confirm_is_parked(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    headers, body = env.pey.pay(qr, env.now_s())
    tx_id = next(iter(env.pey.transactions))
    env.pey.transactions[tx_id] = replace(env.pey.transactions[tx_id], status="PENDING")
    assert env.webhook(headers, body)["result"] == "recheck mismatch"
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "SIGNED"


def test_second_payment_to_same_qr_is_not_a_second_funding(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    env.webhook(*env.pey.pay(qr, env.now_s()))
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200  # pey must not retry a fact we hold
    assert env.call("GET", f"/deals/{deal_id}")["status"] == "FUNDED"
    assert [tx.reason for tx in env.store.ledger(deal_id)].count("FUNDING") == 1


def test_outbox_retry_does_not_create_a_second_qr(env: Env) -> None:
    deal_id, _, _ = sign_both(env)
    env.seen.clear()
    env.drain(deal_id)  # stream redelivers every outbox item
    assert len(env.pey.created) == 1


def test_stale_version_commit_writes_nothing(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    env.webhook(*env.pey.pay(env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"], env.now_s()))
    loaded = env.store.load(deal_id)
    assert loaded is not None
    deal = loaded[0]
    assert isinstance(deal.state, FundedInPerson)
    change = transition(deal, IssueHandoverPass("h"), Ctx(env.clock[0], "BUYER"))
    assert isinstance(change, Changed)
    env.store.commit(deal, change, "IssueHandoverPass", "BUYER", env.clock[0], ())
    with pytest.raises(VersionConflict):  # a second writer that read the same version loses
        env.store.commit(deal, change, "IssueHandoverPass", "BUYER", env.clock[0], ())
    with pytest.raises(Duplicate):  # a fact already applied is refused even at the right version
        fresh = env.store.load(deal_id)
        assert fresh is not None
        tx = next(iter(env.pey.transactions))
        env.store.commit(fresh[0], change, "X", "SYSTEM", env.clock[0], (f"PEYTX#{tx}",))
    assert env.store.events(deal_id).count("PassIssued") == 1


def test_amount_is_parsed_exactly(env: Env) -> None:
    assert env.call("POST", "/deals", {"title": "x", "amount": "10.001"})["http"] == 400
    assert env.call("POST", "/deals", {"title": "x", "amount": "8000.01"})["http"] == 409
    assert parse_mxn("0.01").centavos == 1
