"""F-18 through api.handler on moto: who may cancel, when, and what the invite does afterwards."""

from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up


def create(env: Env) -> dict[str, str]:
    r = env.call("POST", "/deals", {"title": "Guitarra", "amount": "50.00"})
    assert r["http"] == 201
    return r


def test_seller_cancels_and_the_invite_dies(env: Env) -> None:
    r = create(env)
    done = env.call("POST", f"/deals/{r['dealId']}/cancel", {}, r["sellerToken"])
    assert done["http"] == 200 and done["status"] == "CANCELLED" and done["state"] == "Cancelled"
    assert done["cancelledBy"] == "SELLER" and done["ledger"] == {}
    joined = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})
    assert joined["http"] == 409 and joined["error"] == "CANCELLED" and "buyerToken" not in joined
    seen = env.call("GET", f"/deals/{r['dealId']}")
    assert seen["status"] == "CANCELLED" and seen["cancelledBy"] == "SELLER"


def test_buyer_declines_after_joining(env: Env) -> None:
    r = create(env)
    buyer = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})["buyerToken"]
    done = env.call("POST", f"/deals/{r['dealId']}/cancel", {}, buyer)
    assert done["http"] == 200 and done["cancelledBy"] == "BUYER"
    sign = env.call("POST", f"/deals/{r['dealId']}/sign", {"termsHash": "0" * 64}, r["sellerToken"])
    assert sign["http"] == 409


def test_cancel_after_one_signature(env: Env) -> None:
    r = create(env)
    h = env.call("GET", f"/deals/{r['dealId']}")["termsHash"]
    env.call("POST", f"/deals/{r['dealId']}/sign", {"termsHash": h}, r["sellerToken"])
    assert env.call("POST", f"/deals/{r['dealId']}/cancel", {}, r["sellerToken"])["status"] == "CANCELLED"


def test_cancel_in_awaiting_funds_is_refused(env: Env) -> None:
    r = create(env)
    deal_id = r["dealId"]
    buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": r["invite"]})["buyerToken"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, r["sellerToken"])
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, buyer)["state"] == "AwaitingFunds"
    for token in (r["sellerToken"], buyer):
        refused = env.call("POST", f"/deals/{deal_id}/cancel", {}, token)
        assert refused["http"] == 409 and refused["error"] == "NOT_ACCEPTED_IN_STATE"
    assert env.call("GET", f"/deals/{deal_id}")["state"] == "AwaitingFunds"


def test_a_stranger_cannot_cancel(env: Env) -> None:
    r = create(env)
    assert env.call("POST", f"/deals/{r['dealId']}/cancel", {})["http"] == 401
    assert env.call("POST", f"/deals/{r['dealId']}/cancel", {}, "not-a-token")["http"] == 401
    assert env.call("GET", f"/deals/{r['dealId']}")["state"] == "Proposed"


def test_a_join_that_loses_the_race_to_a_cancel_is_refused(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """The seller cancels between the join's read of the deal and its redeeming the invite: the join must not
    hand out a buyer token and a signable view of a cancelled deal."""
    deal = create(env)
    redeem = env.store.redeem_invite

    def cancel_first(*args: Any) -> bool:
        monkeypatch.setattr(env.store, "redeem_invite", redeem)
        assert env.call("POST", f"/deals/{deal['dealId']}/cancel", {}, deal["sellerToken"])["http"] == 200
        return redeem(*args)

    monkeypatch.setattr(env.store, "redeem_invite", cancel_first)
    joined = env.call("POST", f"/deals/{deal['dealId']}/join", {"invite": deal["invite"]})
    assert joined["http"] == 409 and joined["error"] == "CANCELLED"
    assert "buyerToken" not in joined


def test_me_counts_a_cancelled_deal_as_closed(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    made = call(env, "POST", "/deals", {"title": "Bici", "amount": "50.00"}, session=session)
    assert call(env, "POST", f"/deals/{made['dealId']}/cancel", {}, session=session)["http"] == 200
    stats = call(env, "GET", "/me", session=session)["stats"]
    assert stats["closed"] == 1 and stats["active"] == 0
