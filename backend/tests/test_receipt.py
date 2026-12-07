"""The closing receipt: what the parties of a finished deal can read, and what nobody else can."""

from conftest import T0, Env
from test_slice import sign_both

from trato.handlers.wiring import default_policy

SECRETS = ("token", "account", "qr", "pass", "transaction", "payout")


def fund(env: Env, deal_id: str, buyer: str) -> None:
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "Funded"


def release(env: Env) -> tuple[str, str, str]:
    deal_id, seller, buyer = sign_both(env)
    env.clock[0] += 1000
    fund(env, deal_id, buyer)
    env.clock[0] += 1000
    pass_token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    env.clock[0] += 1000
    env.call("POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, seller)
    env.clock[0] += 1000
    env.drain(deal_id)
    return deal_id, seller, buyer


def refund(env: Env) -> tuple[str, str, str]:
    deal_id, seller, buyer = sign_both(env)
    fund(env, deal_id, buyer)
    env.clock[0] += default_policy().meetup_ttl_ms + 1
    env.drain(deal_id)
    return deal_id, seller, buyer


def test_both_parties_get_the_receipt_after_a_release(env: Env) -> None:
    deal_id, seller, buyer = release(env)
    seen = {who: env.call("GET", f"/deals/{deal_id}", token=t) for who, t in (("s", seller), ("b", buyer))}
    assert seen["s"]["state"] == "Closed"
    for view in seen.values():
        r = view["receipt"]
        assert len(r["termsHash"]) == 64 and r["termsHash"] == view["receipt"]["termsHash"]
        assert [s["party"] for s in r["signatures"]] == ["SELLER", "BUYER"]
        assert r["signatures"][0]["at"] == T0 and r["signatures"][1]["at"] == T0
        assert r["paid"] == {"amount": "0.01", "at": T0 + 1000}
        assert r["settlement"] == {"toSeller": "0.01", "toBuyer": "0.00", "fee": "0.00", "reason": "HANDOVER_CONFIRMED"}
        assert r["closedAt"] == T0 + 4000
    assert seen["s"]["receipt"] == seen["b"]["receipt"]


def test_the_receipt_hash_is_the_one_both_parties_signed(env: Env) -> None:
    r = env.call("POST", "/deals", {"title": "Bici", "amount": "0.01"})
    signed_hash = env.call("GET", f"/deals/{r['dealId']}")["termsHash"]
    buyer = env.call("POST", f"/deals/{r['dealId']}/join", {"invite": r["invite"]})["buyerToken"]
    env.call("POST", f"/deals/{r['dealId']}/sign", {"termsHash": signed_hash}, r["sellerToken"])
    env.call("POST", f"/deals/{r['dealId']}/sign", {"termsHash": signed_hash}, buyer)
    env.drain(r["dealId"])
    fund(env, r["dealId"], buyer)
    pass_token = env.call("POST", f"/deals/{r['dealId']}/handover-pass", {}, buyer)["pass"]
    env.call("POST", f"/deals/{r['dealId']}/handover", {"pass": pass_token}, r["sellerToken"])
    env.drain(r["dealId"])
    assert env.call("GET", f"/deals/{r['dealId']}", token=buyer)["receipt"]["termsHash"] == signed_hash


def test_both_parties_get_the_receipt_after_a_refund(env: Env) -> None:
    deal_id, seller, buyer = refund(env)
    for token in (seller, buyer):
        view = env.call("GET", f"/deals/{deal_id}", token=token)
        assert view["state"] == "Closed" and view["status"] == "REFUNDED"
        r = view["receipt"]
        assert r["settlement"] == {
            "toSeller": "0.00",
            "toBuyer": "0.01",
            "fee": "0.00",
            "reason": "MEETUP_DEADLINE_MISSED",
        }
        assert r["paid"]["amount"] == "0.01" and len(r["signatures"]) == 2


def test_an_expired_proposal_has_a_receipt_with_no_payment(env: Env) -> None:
    r = env.call("POST", "/deals", {"title": "Bici", "amount": "0.01"})
    env.clock[0] += 49 * 3600 * 1000
    env.drain(r["dealId"])
    view = env.call("GET", f"/deals/{r['dealId']}", token=r["sellerToken"])
    assert view["state"] == "Expired"
    rec = view["receipt"]
    assert rec["paid"] is None and rec["signatures"] == [] and rec["endedBy"] == "ProposalExpired"
    assert rec["closedAt"] == env.clock[0] and len(rec["termsHash"]) == 64


def test_strangers_and_unfinished_deals_get_no_receipt(env: Env) -> None:
    deal_id, _s, buyer = sign_both(env)
    assert "receipt" not in env.call("GET", f"/deals/{deal_id}", token=buyer)
    done, _seller, buyer = release(env)
    stranger = env.call("GET", f"/deals/{done}")
    assert "receipt" not in stranger and "photos" not in stranger
    assert "receipt" not in env.call("GET", f"/deals/{done}", token="not-a-token")


def test_the_receipt_carries_no_secrets(env: Env) -> None:
    deal_id, _seller, buyer = release(env)
    r = env.call("GET", f"/deals/{deal_id}", token=buyer)["receipt"]
    flat = repr(r).lower()
    assert not any(word in flat for word in SECRETS)
    assert set(r) == {"termsHash", "signatures", "paid", "settlement", "closedAt"}
