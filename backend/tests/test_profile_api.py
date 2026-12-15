"""The profile of an account through `api.handler`: legal name, phone, payout CLABE, privacy notice."""

import json
from dataclasses import asdict
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up
from test_email_accounts import ANA, PW, call, login, mailer, verified_account

from trato.adapters.accounts import AccountConflict
from trato.adapters.fakes import FakeMailer
from trato.config import PRIVACY_VERSION
from trato.handlers import wiring

CLABE = "012000123456789015"
OTHER_CLABE = "638000987654321015"
NAME = "Ana María Pérez"


def pw(password: str = PW) -> dict[str, Any]:
    return {"password": password}


def passkey_proof(phone: Authenticator) -> dict[str, Any]:
    opts = call("POST", "/auth/login/options")
    return {"challengeId": opts["challengeId"], "credential": phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)}


def put_payout(session: str, clabe: str = CLABE, proof: dict[str, Any] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"clabe": clabe}
    if proof is not None:
        body["proof"] = proof
    return call("PUT", "/me/payout", body, session=session)


def profile(session: str) -> dict[str, Any]:
    return call("GET", "/me", session=session)["profile"]


def everything_said(sessions: list[str], extra: list[Any]) -> str:
    """Every /me response, every mail sent and anything else the test collected, as one string."""
    seen = [json.dumps(call("GET", "/me", session=s)) for s in sessions]
    seen += [json.dumps(call("GET", "/me/devices", session=s)) for s in sessions]
    seen += [json.dumps(asdict(m)) for m in mailer().sent]
    return "\n".join(seen + [json.dumps(e) for e in extra])


def test_an_empty_profile_is_all_null(env: Env) -> None:
    session = verified_account(env)
    assert profile(session) == {"legalName": None, "phone": None, "clabe": None, "privacy": None}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/me"),
        ("PATCH", "/me/profile"),
        ("PUT", "/me/payout"),
        ("DELETE", "/me/payout"),
        ("POST", "/me/privacy"),
    ],
)
def test_every_route_needs_a_session(env: Env, method: str, path: str) -> None:
    body = {"legalName": NAME, "clabe": CLABE, "version": PRIVACY_VERSION, "proof": pw()}
    assert call(method, path, body)["http"] == 401
    assert call(method, path, body, session="not-a-session")["http"] == 401


def test_the_name_and_phone_are_set_normalized_and_unverified(env: Env) -> None:
    session = verified_account(env)
    r = call(
        "PATCH", "/me/profile", {"legalName": "  Ana   María Pérez ", "phone": "+52 81 1234-5678"}, session=session
    )
    assert r["http"] == 200
    assert r["profile"]["legalName"] == NAME
    assert r["profile"]["phone"] == {"number": "8112345678", "verified": False}
    assert profile(session)["phone"] == {"number": "8112345678", "verified": False}


def test_the_phone_is_optional_and_can_be_removed(env: Env) -> None:
    session = verified_account(env)
    assert call("PATCH", "/me/profile", {"legalName": NAME}, session=session)["profile"]["phone"] is None
    call("PATCH", "/me/profile", {"legalName": NAME, "phone": "8112345678"}, session=session)
    assert call("PATCH", "/me/profile", {"legalName": NAME, "phone": ""}, session=session)["profile"]["phone"] is None


@pytest.mark.parametrize("bad", ["", "A", "Ana 2", "<b>Ana</b>", "x" * 121, None, 5])
def test_a_bad_legal_name_is_a_clean_400_in_spanish(env: Env, bad: object) -> None:
    session = verified_account(env)
    r = call("PATCH", "/me/profile", {"legalName": bad}, session=session)
    assert r["http"] == 400 and r["error"] == "LEGAL_NAME_INVALID" and "nombre" in r["detail"]
    assert profile(session)["legalName"] is None


def test_a_bad_phone_is_a_clean_400_and_changes_nothing(env: Env) -> None:
    session = verified_account(env)
    r = call("PATCH", "/me/profile", {"legalName": NAME, "phone": "12345"}, session=session)
    assert r["http"] == 400 and r["error"] == "PHONE_INVALID" and "celular" in r["detail"]
    assert profile(session)["legalName"] is None


def test_the_payout_needs_a_proof(env: Env) -> None:
    session = verified_account(env)
    r = put_payout(session)
    assert r["http"] == 403 and r["error"] == "PROOF_REQUIRED"
    assert profile(session)["clabe"] is None


def test_the_payout_refuses_a_wrong_password(env: Env) -> None:
    session = verified_account(env)
    r = put_payout(session, proof=pw("otra contraseña larga"))
    assert r["http"] == 403 and r["error"] == "PROOF_INVALID"
    assert profile(session)["clabe"] is None


def test_the_payout_refuses_a_passkey_of_another_account(env: Env) -> None:
    session = verified_account(env)
    stranger = Authenticator()
    assert sign_up_http(env, stranger) == 200
    r = put_payout(session, proof=passkey_proof(stranger))
    assert r["http"] == 403 and r["error"] == "PROOF_INVALID"
    assert profile(session)["clabe"] is None


def sign_up_http(env: Env, phone: Authenticator) -> int:
    return int(sign_up(env, phone, "Otra")["http"])


def test_a_stolen_session_cannot_redirect_a_saved_payout(env: Env) -> None:
    session = verified_account(env)
    assert put_payout(session, proof=pw())["http"] == 200
    stolen = login()["session"]
    assert put_payout(stolen, OTHER_CLABE)["http"] == 403
    assert call("DELETE", "/me/payout", session=stolen)["http"] == 403
    assert profile(session)["clabe"] == {"bank": "BBVA México", "last4": "9015"}


def test_a_payout_set_with_the_password_is_masked_and_the_owner_is_mailed(env: Env) -> None:
    session = verified_account(env)
    r = put_payout(session, proof=pw())
    assert r["http"] == 200 and r["profile"]["clabe"] == {"bank": "BBVA México", "last4": "9015"}
    mail = mailer().sent[-1]
    assert mail.to == ANA and "9015" in mail.body and CLABE not in mail.body and CLABE[:14] not in mail.body


def test_a_payout_set_with_a_passkey_of_the_account(env: Env) -> None:
    phone = Authenticator()
    session = sign_up(env, phone)["session"]
    r = put_payout(session, proof=passkey_proof(phone))
    assert r["http"] == 200 and r["profile"]["clabe"]["last4"] == "9015"


def test_a_bad_clabe_is_a_clean_400_before_the_proof(env: Env) -> None:
    session = verified_account(env)
    for bad in ("012000123456789016", "999000123456789010", "01200012345678901", "012 000123456789015", "abc"):
        r = put_payout(session, bad, proof=pw())
        assert r["http"] == 400 and r["error"] == "CLABE_INVALID" and "CLABE" in r["detail"], bad
    assert call("PUT", "/me/payout", {"proof": pw()}, session=session)["http"] == 400
    assert profile(session)["clabe"] is None


def test_removing_the_payout_needs_the_proof_and_mails_the_last_4(env: Env) -> None:
    session = verified_account(env)
    put_payout(session, proof=pw())
    assert call("DELETE", "/me/payout", session=session)["http"] == 403
    assert profile(session)["clabe"] is not None
    r = call("DELETE", "/me/payout", {"proof": pw()}, session=session)
    assert r["http"] == 200 and r["profile"]["clabe"] is None
    mail = mailer().sent[-1]
    assert "9015" in mail.body and CLABE not in mail.body
    assert call("DELETE", "/me/payout", {"proof": pw()}, session=session)["http"] == 404


def test_an_account_without_email_is_not_mailed_and_still_works(env: Env) -> None:
    phone = Authenticator()
    session = sign_up(env, phone)["session"]
    before = len(mailer().sent)
    assert put_payout(session, proof=passkey_proof(phone))["http"] == 200
    assert len(mailer().sent) == before


def test_it_never_changes_another_account(env: Env) -> None:
    ana = verified_account(env)
    other_phone = Authenticator()
    other = sign_up(env, other_phone)["session"]
    put_payout(other, OTHER_CLABE, proof=passkey_proof(other_phone))
    call("PATCH", "/me/profile", {"legalName": "Otra Persona"}, session=other)
    call("POST", "/me/privacy", {"version": PRIVACY_VERSION}, session=other)
    snapshot = profile(other)
    put_payout(ana, proof=pw())
    call("PATCH", "/me/profile", {"legalName": NAME, "phone": "8112345678"}, session=ana)
    put_payout(ana, proof=passkey_proof(other_phone))  # a proof of the other account on this one
    call("DELETE", "/me/payout", {"proof": pw()}, session=ana)
    assert profile(other) == snapshot
    assert profile(ana)["clabe"] is None


def test_the_full_clabe_is_in_no_response_and_no_mail(env: Env) -> None:
    session = verified_account(env)
    seen: list[Any] = [
        call("PATCH", "/me/profile", {"legalName": NAME, "phone": "8112345678"}, session=session),
        put_payout(session, proof=pw()),
        put_payout(session, OTHER_CLABE, proof=pw()),
        put_payout(session, "012000123456789016", proof=pw()),
        call("POST", "/me/privacy", {"version": PRIVACY_VERSION}, session=session),
        login(),
    ]
    text = everything_said([session], seen)
    assert "9015" in text and "BBVA" in text  # the mask is there, so the search is looking at the right text
    assert CLABE not in text and OTHER_CLABE not in text
    assert CLABE[:17] not in text and OTHER_CLABE[:17] not in text
    assert isinstance(mailer(), FakeMailer)


def test_the_privacy_notice_current_version_is_accepted_with_its_time(env: Env) -> None:
    session = verified_account(env)
    env.clock[0] += 5000
    r = call("POST", "/me/privacy", {"version": PRIVACY_VERSION}, session=session)
    assert r["http"] == 200 and r["profile"]["privacy"] == {"version": PRIVACY_VERSION, "at": env.clock[0]}
    assert profile(session)["privacy"] == {"version": PRIVACY_VERSION, "at": env.clock[0]}


@pytest.mark.parametrize("version", ["2020-01", "", None, 1, PRIVACY_VERSION + "x"])
def test_any_other_privacy_version_is_refused(env: Env, version: object) -> None:
    session = verified_account(env)
    r = call("POST", "/me/privacy", {"version": version}, session=session)
    assert r["http"] == 400 and r["error"] == "PRIVACY_VERSION_STALE" and "aviso" in r["detail"]
    assert profile(session)["privacy"] is None


def test_a_payout_change_racing_a_reset_loses(env: Env) -> None:
    session = verified_account(env)
    account_id = call("GET", "/me", session=session)["account"]["id"]
    accounts = wiring.get().accounts
    account = accounts.get(account_id)
    assert account is not None
    with pytest.raises(AccountConflict):
        accounts.set_payout(account_id, CLABE, account.epoch + "-moved")
    with pytest.raises(AccountConflict):
        accounts.set_payout(account_id, None, account.epoch + "-moved")
    after = accounts.get(account_id)
    assert after is not None and after.payout_clabe is None


def test_the_clabe_is_not_in_the_repr_of_an_account(env: Env) -> None:
    session = verified_account(env)
    put_payout(session, proof=pw())
    account_id = call("GET", "/me", session=session)["account"]["id"]
    account = wiring.get().accounts.get(account_id)
    assert account is not None and account.payout_clabe == CLABE
    assert CLABE not in repr(account) and CLABE not in str(account)
