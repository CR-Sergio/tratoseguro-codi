"""F-23: each party sees the other party's record (released deals, account since) and nothing else."""

import json

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up
from test_hide_deals import Pair, hide


def released_once(env: Env) -> Pair:
    p = Pair(env)
    p.reach("Closed")
    assert p.state() == "Closed"
    return p


def fresh(env: Env, seller: str) -> dict[str, str]:
    made = call(env, "POST", "/deals", {"title": "Bici", "amount": "20.00"}, session=seller)
    assert made["http"] == 201
    return made


def test_buyer_sees_seller_record_in_the_join_response_and_the_deal(env: Env) -> None:
    p = released_once(env)
    made = fresh(env, p.seller)
    joined = call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=p.buyer)
    seller_since = call(env, "GET", "/me", session=p.seller)["account"]["createdAt"]
    assert joined["counterpart"] == {"account": True, "released": 1, "since": seller_since}
    again = call(env, "GET", f"/deals/{made['dealId']}", session=p.buyer)
    assert again["counterpart"] == joined["counterpart"]


def test_seller_sees_buyer_record_once_the_buyer_joins(env: Env) -> None:
    p = released_once(env)
    made = fresh(env, p.seller)
    before = call(env, "GET", f"/deals/{made['dealId']}", session=p.seller)
    assert "counterpart" not in before and "counterpart" not in made
    call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=p.buyer)
    after = call(env, "GET", f"/deals/{made['dealId']}", session=p.seller)
    assert after["counterpart"]["account"] is True and after["counterpart"]["released"] == 1


def test_zero_released(env: Env) -> None:
    seller = sign_up(env, Authenticator(), "A")["session"]
    buyer = sign_up(env, Authenticator(), "B")["session"]
    made = fresh(env, seller)
    joined = call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=buyer)
    assert joined["counterpart"]["released"] == 0


def test_hidden_released_deal_still_counts(env: Env) -> None:
    p = released_once(env)
    assert hide(env, p.seller, p.id)["http"] == 200
    made = fresh(env, p.seller)
    joined = call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=p.buyer)
    assert joined["counterpart"]["released"] == 1


def test_no_account_on_the_other_side(env: Env) -> None:
    made = call(env, "POST", "/deals", {"title": "Bici", "amount": "20.00"})
    joined = call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]})
    assert joined["counterpart"] == {"account": False}
    buyer = joined["buyerToken"]
    assert call(env, "GET", f"/deals/{made['dealId']}", token=buyer)["counterpart"] == {"account": False}
    seller_view = call(env, "GET", f"/deals/{made['dealId']}", token=made["sellerToken"])
    assert seller_view["counterpart"] == {"account": False}


def test_response_leaks_no_email_account_id_or_other_deal(env: Env) -> None:
    p = released_once(env)
    made = fresh(env, p.seller)
    joined = call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=p.buyer)
    assert set(joined["counterpart"]) == {"account", "released", "since"}
    seller_id = call(env, "GET", "/me", session=p.seller)["account"]["id"]
    raw = json.dumps(joined)
    assert p.id not in raw and seller_id not in raw and "@" not in json.dumps(joined["counterpart"])


def test_a_stranger_still_gets_no_record(env: Env) -> None:
    p = released_once(env)
    made = fresh(env, p.seller)
    assert "counterpart" not in call(env, "GET", f"/deals/{made['dealId']}")
    stranger = sign_up(env, Authenticator(), "C")["session"]
    assert "counterpart" not in call(env, "GET", f"/deals/{made['dealId']}", session=stranger)
    refused = call(env, "POST", f"/deals/{made['dealId']}/sign", {"termsHash": "x"}, session=stranger)
    assert refused["http"] == 401
