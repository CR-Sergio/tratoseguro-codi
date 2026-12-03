"""Accounts and passkeys through `api.handler` on moto: register, second phone, deals in the history,
claim, one-time challenges, logout, and the CoDi charge staying with the buyer."""

import json
from typing import Any

from authenticator import Authenticator
from conftest import Env

from trato.handlers import api

ORIGIN, RP = "http://localhost:8787", "localhost"


def call(
    env: Env, method: str, path: str, body: dict[str, Any] | None = None, token: str = "", session: str = ""
) -> dict[str, Any]:
    headers = {"authorization": f"Bearer {token}"} if token else {}
    if session:
        headers["x-trato-session"] = session
    event = {"requestContext": {"http": {"method": method}}, "rawPath": path, "headers": headers}
    r = api.handler({**event, "body": json.dumps(body or {})})
    return {**json.loads(r["body"]), "http": r["statusCode"]}


def sign_up(env: Env, phone: Authenticator, name: str = "Ana") -> dict[str, Any]:
    opts = call(env, "POST", "/auth/register/options", {"displayName": name})
    assert opts["http"] == 200 and opts["publicKey"]["authenticatorSelection"]["userVerification"] == "required"
    cred = phone.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    return call(env, "POST", "/auth/register/verify", {"challengeId": opts["challengeId"], "credential": cred})


def sign_in(env: Env, phone: Authenticator, **kw: Any) -> dict[str, Any]:
    opts = call(env, "POST", "/auth/login/options")
    assert "allowCredentials" not in opts["publicKey"]
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP, **kw)
    return call(env, "POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": cred})


def full_deal(env: Env, session: str = "") -> dict[str, Any]:
    made = call(env, "POST", "/deals", {"title": "Guitarra", "amount": "50.00"}, session=session)
    assert made["http"] == 201
    return made


def fund(env: Env, made: dict[str, Any]) -> str:
    """Join, both sign, pay the CoDi QR. Returns the buyer token."""
    deal_id = made["dealId"]
    buyer = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})["buyerToken"]
    h = call(env, "GET", f"/deals/{deal_id}")["termsHash"]
    for t in (made["sellerToken"], buyer):
        assert call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, t)["http"] == 200
    env.drain(deal_id)
    qr = call(env, "GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200
    env.drain(deal_id)
    return buyer


def test_register_then_sign_in_on_a_second_phone_with_the_same_passkey(env: Env) -> None:
    phone = Authenticator()
    made = sign_up(env, phone)
    assert made["http"] == 200 and made["account"]["displayName"] == "Ana" and made["session"]
    assert call(env, "GET", "/me", session=made["session"])["account"]["id"] == made["account"]["id"]
    second = sign_in(env, phone)  # a new browser, no session yet: the passkey alone is enough
    assert second["http"] == 200 and second["account"]["id"] == made["account"]["id"]
    assert second["session"] != made["session"]


def test_signed_in_deal_shows_in_history_with_its_movements(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    made = full_deal(env, session)
    assert made["linked"] is True
    fund(env, made)
    deals = call(env, "GET", "/me/deals", session=session)["deals"]
    assert [d["dealId"] for d in deals] == [made["dealId"]]
    d = deals[0]
    assert d["role"] == "SELLER" and d["title"] == "Guitarra" and d["amount"] == "50.00" and d["status"] == "FUNDED"
    assert {"reason": "FUNDING", "amount": "50.00"} in d["movements"]
    me = call(env, "GET", "/me", session=session)
    assert me["stats"] == {"active": 1, "closed": 0, "protectedAmount": "50.00"}
    # the session alone acts as the seller, with no capability token
    assert call(env, "GET", f"/deals/{made['dealId']}", session=session)["you"] == "SELLER"


def test_buyer_joining_signed_in_sees_the_charge_after_a_new_sign_in(env: Env) -> None:
    seller = sign_up(env, Authenticator(), "Vendedor")["session"]
    buyer_phone = Authenticator()
    buyer = sign_up(env, buyer_phone, "Comprador")["session"]
    made = full_deal(env, seller)
    deal_id = made["dealId"]
    joined = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]}, session=buyer)
    assert joined["linked"] is True
    h = call(env, "GET", f"/deals/{deal_id}")["termsHash"]
    for who in (seller, buyer):
        assert call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, session=who)["http"] == 200
    env.drain(deal_id)
    on_new_phone = sign_in(env, buyer_phone)["session"]
    assert "charge" in call(env, "GET", f"/deals/{deal_id}", session=on_new_phone)
    for no_charge in (call(env, "GET", f"/deals/{deal_id}", session=seller), call(env, "GET", f"/deals/{deal_id}")):
        assert "charge" not in no_charge
    # an account that is not on the deal sees nothing special
    stranger = sign_up(env, Authenticator(), "Otro")["session"]
    assert "charge" not in call(env, "GET", f"/deals/{deal_id}", session=stranger)
    assert call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, session=stranger)["http"] == 401


def test_claim_a_deal_by_token_and_a_second_claim_is_refused(env: Env) -> None:
    made = full_deal(env)  # created with no account
    first = sign_up(env, Authenticator(), "Ana")["session"]
    other = sign_up(env, Authenticator(), "Beto")["session"]
    claimed = call(
        env, "POST", "/me/deals/claim", {"dealId": made["dealId"], "token": made["sellerToken"]}, session=first
    )
    assert claimed["http"] == 200 and claimed["deal"]["you"] == "SELLER"
    assert (
        call(env, "POST", "/me/deals/claim", {"dealId": made["dealId"], "token": made["sellerToken"]}, session=first)[
            "http"
        ]
        == 200
    )  # same account again: nothing changes
    again = call(
        env, "POST", "/me/deals/claim", {"dealId": made["dealId"], "token": made["sellerToken"]}, session=other
    )
    assert again["http"] == 409 and again["error"] == "ALREADY_LINKED"
    wrong = call(env, "POST", "/me/deals/claim", {"dealId": made["dealId"], "token": "guess"}, session=other)
    assert wrong["http"] == 403
    assert call(env, "GET", "/me/deals", session=other)["deals"] == []
    assert call(env, "POST", "/me/deals/claim", {"dealId": made["dealId"], "token": made["sellerToken"]})["http"] == 401


def test_a_challenge_works_once(env: Env) -> None:
    phone = Authenticator()
    sign_up(env, phone)
    opts = call(env, "POST", "/auth/login/options")
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred}
    assert call(env, "POST", "/auth/login/verify", body)["http"] == 200
    replay = call(env, "POST", "/auth/login/verify", body)
    assert replay["http"] == 400 and replay["error"] == "CHALLENGE_INVALID"


def test_a_failed_attempt_burns_the_challenge_and_an_expired_one_is_refused(env: Env) -> None:
    phone = Authenticator()
    sign_up(env, phone)
    opts = call(env, "POST", "/auth/login/options")
    bad = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP, tamper=True)
    assert (
        call(env, "POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": bad})["http"] == 401
    )
    good = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)
    assert (
        call(env, "POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": good})["http"] == 400
    )
    late = call(env, "POST", "/auth/login/options")
    env.clock[0] += 6 * 60 * 1000
    cred = phone.get(late["publicKey"]["challenge"], ORIGIN, RP)
    expired = call(env, "POST", "/auth/login/verify", {"challengeId": late["challengeId"], "credential": cred})
    assert expired["http"] == 400 and expired["error"] == "CHALLENGE_INVALID"


def test_a_login_challenge_cannot_register_and_a_device_challenge_needs_its_session(env: Env) -> None:
    phone, intruder = Authenticator(), Authenticator()
    mine = sign_up(env, phone)
    opts = call(env, "POST", "/me/devices/options", session=mine["session"])
    cred = intruder.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred}
    assert call(env, "POST", "/auth/register/verify", body)["http"] == 400  # wrong kind: and it is now burnt
    login = call(env, "POST", "/auth/login/options")
    cred = intruder.create(login["publicKey"]["challenge"], ORIGIN, RP)
    assert (
        call(env, "POST", "/auth/register/verify", {"challengeId": login["challengeId"], "credential": cred})["http"]
        == 400
    )
    # a stolen device challenge does not work for another account's session
    other = sign_up(env, Authenticator(), "Otra")
    opts = call(env, "POST", "/me/devices/options", session=mine["session"])
    cred = intruder.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    stolen = call(
        env,
        "POST",
        "/me/devices/verify",
        {"challengeId": opts["challengeId"], "credential": cred},
        session=other["session"],
    )
    assert stolen["http"] == 400
    assert sign_in(env, intruder)["http"] == 401  # the intruder's key was never added


def test_add_a_device_then_sign_in_with_it(env: Env) -> None:
    first, second = Authenticator(-7), Authenticator(-257)
    mine = sign_up(env, first)
    opts = call(env, "POST", "/me/devices/options", session=mine["session"])
    assert [c["id"] for c in opts["publicKey"]["excludeCredentials"]] == [first.id]
    cred = second.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    added = call(
        env,
        "POST",
        "/me/devices/verify",
        {"challengeId": opts["challengeId"], "credential": cred},
        session=mine["session"],
    )
    assert added["http"] == 200 and len(added["account"]["credentials"]) == 2
    assert sign_in(env, second)["account"]["id"] == mine["account"]["id"]


def test_sign_in_rejections(env: Env) -> None:
    phone = Authenticator()
    account = sign_up(env, phone)["account"]
    assert sign_in(env, Authenticator())["http"] == 401  # unknown passkey
    assert sign_in(env, phone, user_handle=b"someone-else")["http"] == 401
    assert sign_in(env, phone, user_handle=account["id"].encode())["http"] == 200
    assert sign_in(env, phone, count=1)["http"] == 401  # sign count went backwards
    assert sign_up(env, phone)["http"] == 409  # the same passkey cannot found a second account


def test_logout_kills_the_session(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    assert call(env, "GET", "/me", session=session)["http"] == 200
    assert call(env, "POST", "/auth/logout", session=session)["http"] == 200
    assert call(env, "GET", "/me", session=session)["http"] == 401
    assert call(env, "POST", "/deals", {"title": "x", "amount": "1.00"}, session=session)["http"] == 401


def test_session_expires_and_rename_works(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    assert (
        call(env, "POST", "/me", {"displayName": "  Ana   María "}, session=session)["account"]["displayName"]
        == "Ana María"
    )
    assert call(env, "POST", "/me", {"displayName": ""}, session=session)["http"] == 400
    env.clock[0] += 31 * 24 * 3600 * 1000
    assert call(env, "GET", "/me", session=session)["http"] == 401


def test_the_table_keeps_no_session_token_in_clear(env: Env) -> None:
    made = sign_up(env, Authenticator())
    raw = json.dumps(env.store.db.scan(TableName=env.store.table)["Items"])
    assert made["session"] not in raw


def test_charge_is_still_only_the_buyers_when_the_seller_is_signed_in_and_joins_himself(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    made = full_deal(env, session)
    deal_id = made["dealId"]
    own = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]}, session=session)
    assert own["http"] == 201 and own["linked"] is False  # one account cannot be both parties
    h = call(env, "GET", f"/deals/{deal_id}")["termsHash"]
    call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, made["sellerToken"])
    call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, own["buyerToken"])
    env.drain(deal_id)
    assert "charge" not in call(env, "GET", f"/deals/{deal_id}", session=session)
    assert "charge" in call(env, "GET", f"/deals/{deal_id}", token=own["buyerToken"], session=session)
