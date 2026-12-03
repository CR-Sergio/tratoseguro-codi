"""The fields the web app reads from `GET /deals/<id>`: who signed, the deadline of the current state,
the charge expiry for the buyer, whether a pass exists, and how the money was settled."""

from conftest import T0, Env

from trato.handlers.wiring import HOUR_MS


def test_second_signer_can_read_the_terms_hash_after_the_first_signature(env: Env) -> None:
    r = env.call("POST", "/deals", {"title": "Bici rodada 29", "amount": "0.01"})
    deal_id, seller = r["dealId"], r["sellerToken"]
    buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": r["invite"]})["buyerToken"]
    first = env.call("GET", f"/deals/{deal_id}", token=buyer)
    assert first["signedBy"] == [] and first["you"] == "BUYER" and first["deadline"] == T0 + 48 * HOUR_MS

    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": first["termsHash"]}, seller)
    after = env.call("GET", f"/deals/{deal_id}", token=buyer)
    assert after["state"] == "PartiallySigned" and after["signedBy"] == ["SELLER"]
    signed = env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": after["termsHash"]}, buyer)
    assert signed["state"] == "AwaitingFunds" and signed["due"] == "0.01" and signed["received"] == "0.00"


def test_view_walks_the_journey_with_deadlines_pass_and_settlement(env: Env) -> None:
    r = env.call("POST", "/deals", {"title": "iPhone 13", "amount": "0.01"})
    deal_id, seller = r["dealId"], r["sellerToken"]
    buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": r["invite"]})["buyerToken"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller)
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, buyer)
    env.drain(deal_id)

    pay = env.call("GET", f"/deals/{deal_id}", token=buyer)
    assert pay["deadline"] == T0 + 24 * HOUR_MS and pay["charge"]["expiresAt"] > T0
    assert "charge" not in env.call("GET", f"/deals/{deal_id}", token=seller)
    assert env.call("GET", f"/deals/{deal_id}")["you"] is None

    env.webhook(*env.pey.pay(pay["charge"]["qrId"], env.now_s()))
    funded = env.call("GET", f"/deals/{deal_id}", token=seller)
    assert funded["status"] == "FUNDED" and funded["passIssued"] is False
    assert funded["deadline"] == T0 + 72 * HOUR_MS

    pass_token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    assert env.call("GET", f"/deals/{deal_id}", token=seller)["passIssued"] is True
    env.call("POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, seller)
    env.drain(deal_id)

    closed = env.call("GET", f"/deals/{deal_id}", token=buyer)
    assert closed["status"] == "RELEASED"
    assert closed["settlement"] == {"toSeller": "0.01", "toBuyer": "0.00", "reason": "HANDOVER_CONFIRMED"}
