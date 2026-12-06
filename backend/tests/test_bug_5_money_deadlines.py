"""B-5: the CoDi QR must not outlive the deal's funding deadline, and a deal that holds money cannot be hidden."""

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up
from test_timers import signed_not_drained

from trato.handlers import timers
from trato.handlers.wiring import default_policy


def test_qr_expiry_comes_from_the_deal_deadline_not_from_when_the_outbox_ran(env: Env) -> None:
    deal_id = signed_not_drained(env)
    env.clock[0] += 10 * 60_000  # the outbox runs 10 minutes late
    env.drain(deal_id)
    loaded = env.store.load(deal_id)
    assert loaded is not None
    s = loaded[0].state
    assert s.charge is not None  # type: ignore[union-attr]
    assert s.charge.expires_at <= s.funding_deadline  # type: ignore[union-attr]


def test_no_qr_is_made_once_the_deadline_has_passed(env: Env) -> None:
    deal_id = signed_not_drained(env)
    env.clock[0] += default_policy().funding_ttl_ms + 1
    env.drain(deal_id)
    assert env.pey.qrs == {}


def test_a_deal_holding_late_funds_cannot_be_hidden(env: Env) -> None:
    seller_s = sign_up(env, Authenticator(), "Vendedor")["session"]
    buyer_s = sign_up(env, Authenticator(), "Comprador")["session"]
    made = call(env, "POST", "/deals", {"title": "Bici", "amount": "50.00"}, session=seller_s)
    d, h = made["dealId"], made["termsHash"]
    assert call(env, "POST", f"/deals/{d}/join", {"invite": made["invite"]}, session=buyer_s)["linked"]
    assert call(env, "POST", f"/deals/{d}/sign", {"termsHash": h}, session=seller_s)["http"] == 200
    assert call(env, "POST", f"/deals/{d}/sign", {"termsHash": h}, session=buyer_s)["http"] == 200
    env.drain(d)
    qr = call(env, "GET", f"/deals/{d}", session=buyer_s)["charge"]["qrId"]
    env.clock[0] += default_policy().funding_ttl_ms + 1
    assert timers.handler({"dealId": d, "timer": "FUNDING"})["result"] == "Applied"
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200  # a payment already in flight
    deal = call(env, "GET", f"/deals/{d}", session=buyer_s)
    assert deal["state"] == "Expired" and deal["ledger"][f"liability:late_funds:{d}"] == "-50.00"
    for session in (buyer_s, seller_s):
        assert call(env, "POST", f"/me/deals/{d}/hide", session=session)["http"] == 409


def test_no_qr_is_made_when_less_than_peys_minimum_life_is_left(env: Env) -> None:
    """pey stretches any QR to at least 360 s, so a QR made with less time left would outlive the deal."""
    deal_id = signed_not_drained(env)
    env.clock[0] += default_policy().funding_ttl_ms - 300_000  # the outbox runs with 5 minutes left
    env.drain(deal_id)
    assert env.pey.qrs == {}
