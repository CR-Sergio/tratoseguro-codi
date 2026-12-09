"""F-31: what the party screens rely on. A deal signed with no mediators answers DISPUTES_OFF, and a release that
went through a dispute counts neither in `counterpart` nor in the `disputed` flag Cuenta reads."""

from dataclasses import replace

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up
from test_disputes_slice import file, funded_with_tokens
from test_hide_deals import Pair

from trato.handlers import wiring
from trato.handlers.wiring import default_policy


def test_a_deal_made_with_no_mediators_answers_disputes_off(env: Env) -> None:
    deps = wiring.get()
    wiring.use(replace(deps, policy=default_policy(disputes=False)))
    try:
        deal_id, seller, _, _ = funded_with_tokens(env)
        env.clock[0] += 3_600_000
        r = file(env, deal_id, "dispute", seller, "Entregué")
    finally:
        wiring.use(deps)
    assert r["http"] == 409 and r["error"] == "DISPUTES_OFF"


def second_deal_released_through_a_dispute(env: Env, p: Pair) -> str:
    made = call(env, "POST", "/deals", {"title": "Guitarra", "amount": "50.00"}, session=p.seller)
    deal_id = made["dealId"]
    assert call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]}, session=p.buyer)["http"] == 201
    terms = call(env, "GET", f"/deals/{deal_id}")["termsHash"]
    for who in (p.seller, p.buyer):
        assert call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": terms}, session=who)["http"] == 200
    env.drain(deal_id)
    qr = call(env, "GET", f"/deals/{deal_id}", session=p.buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200
    env.clock[0] += 3_600_000
    opened = call(env, "POST", f"/deals/{deal_id}/dispute", {"statement": "Entregué", "photos": []}, session=p.seller)
    assert opened["http"] == 200 and opened["state"] == "Disputed"
    token = call(env, "POST", f"/deals/{deal_id}/handover-pass", {}, session=p.buyer)["pass"]
    assert call(env, "POST", f"/deals/{deal_id}/handover", {"pass": token}, session=p.seller)["state"] == "Settling"
    env.drain(deal_id)
    assert call(env, "GET", f"/deals/{deal_id}", session=p.seller)["status"] == "RELEASED"
    return str(deal_id)


def test_a_release_through_a_dispute_counts_in_neither_reputation(env: Env) -> None:
    wiring.get().mediators = {"m" * 22: frozenset({"c" * 22})}
    p = Pair(env)
    p.reach("Closed")
    disputed_id = second_deal_released_through_a_dispute(env, p)

    mine = {d["dealId"]: d for d in call(env, "GET", "/me/deals", session=p.seller)["deals"]}
    assert mine[p.id]["disputed"] is False and mine[disputed_id]["disputed"] is True
    cuenta = sum(1 for d in mine.values() if d["status"] == "RELEASED" and not d["disputed"])
    assert cuenta == 1

    made = call(env, "POST", "/deals", {"title": "Bici", "amount": "20.00"}, session=p.seller)
    joined = call(
        env,
        "POST",
        f"/deals/{made['dealId']}/join",
        {"invite": made["invite"]},
        session=sign_up(env, Authenticator(), "C")["session"],
    )
    assert joined["counterpart"]["released"] == 1
