"""The seller never holds a buyer token: the buyer's token is minted when the one-time invite is
redeemed, the invite works once, and the table stores only hashes."""

import json

import pytest
from conftest import Env


def create(env: Env) -> dict[str, str]:
    r = env.call("POST", "/deals", {"title": "Guitarra", "amount": "0.01"})
    assert r["http"] == 201
    return r


def test_create_gives_the_seller_no_buyer_token(env: Env) -> None:
    r = create(env)
    assert "buyerToken" not in r and r["invite"] and r["sellerToken"]


def test_invite_is_redeemed_once(env: Env) -> None:
    r = create(env)
    first = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})
    assert first["http"] == 201 and first["buyerToken"]
    again = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})
    assert again["http"] == 409 and again["error"] == "INVITE_USED" and "buyerToken" not in again


def test_wrong_invite_mints_nothing(env: Env) -> None:
    r = create(env)
    assert env.call("POST", f"/deals/{r['dealId']}/join", {"invite": "guess"})["http"] == 409
    assert env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})["http"] == 201


def test_seller_token_cannot_act_as_buyer(env: Env) -> None:
    r = create(env)
    deal_id, seller = r["dealId"], r["sellerToken"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller)["state"] == "PartiallySigned"
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller) == {
        "http": 200,
        "noop": "DUPLICATE_FACT",
    }


def test_table_keeps_only_token_hashes(env: Env) -> None:
    r = create(env)
    buyer = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})["buyerToken"]
    raw = json.dumps(env.store.db.scan(TableName=env.store.table)["Items"])
    for secret in (r["sellerToken"], r["invite"], buyer):
        assert secret not in raw


@pytest.mark.xfail(strict=True, reason="repro: GET /deals/<id> shows the charge to anyone")
def test_seller_who_redeems_his_own_invite_leaves_the_real_buyer_nothing_to_pay(env: Env) -> None:
    """Verifier repro at 18ca2e0: the seller redeemed his own invite, signed as both parties, and a real
    buyer paid the QR that GET /deals/<id> showed to anyone. The charge must reach only the holder of the
    buyer token, so if the seller self-redeems the only possible payer is the seller himself."""
    r = create(env)
    deal_id, seller = r["dealId"], r["sellerToken"]
    fake_buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": r["invite"]})["buyerToken"]
    refused = env.call("POST", f"/deals/{deal_id}/join", {"invite": r["invite"]})
    assert refused["http"] == 409 and refused["error"] == "INVITE_USED"
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller)
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, fake_buyer)["state"] == "AwaitingFunds"
    env.drain(deal_id)
    for token in ("", "not-a-token", seller):  # the real buyer holds no token; the seller's is not the payer's
        view = env.call("GET", f"/deals/{deal_id}", token=token)
        assert view["http"] == 200 and view["state"] == "AwaitingFunds" and "charge" not in view
    assert env.call("GET", f"/deals/{deal_id}", token=fake_buyer)["charge"]["qrId"]
    assert "do not pay" in refused["detail"].lower()  # and the refused buyer is told so
