"""B-3: account recovery locks a thief out, and a stranger cannot lock the owner out.
Design: docs/design/account-recovery.md. Each test failed on 521e4f4."""

from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP
from test_email_accounts import PW, call, forgot, login, mailer, register, reset, verified_account
from test_webauthn import login as assert_passkey
from test_webauthn import stored_of

from trato.adapters.webauthn import WebAuthnError
from trato.handlers import accounts_routes

ANA = "ana@correo.com"
NEW_PW = "otra contraseña nueva"
MIN = 60 * 1000


def add_passkey(session: str, phone: Authenticator) -> dict[str, Any]:
    opts = call("POST", "/me/devices/options", session=session)
    if opts["http"] != 200:
        return opts
    cred = phone.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    return call("POST", "/me/devices/verify", {"challengeId": opts["challengeId"], "credential": cred}, session=session)


def passkey_sign_in(phone: Authenticator, **kw: Any) -> dict[str, Any]:
    opts = call("POST", "/auth/login/options")
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP, **kw)
    return call("POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": cred})


def passkey_sign_up(phone: Authenticator, name: str = "Beto") -> dict[str, Any]:
    opts = call("POST", "/auth/register/options", {"displayName": name})
    cred = phone.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    return call("POST", "/auth/register/verify", {"challengeId": opts["challengeId"], "credential": cred})


def owner_resets() -> dict[str, Any]:
    assert forgot(ANA)["http"] == 202
    done = reset(ANA, mailer().last_code(ANA), NEW_PW)
    assert done["http"] == 200, done
    return done


# ---- 1. a planted passkey ----
def test_a_session_older_than_five_minutes_cannot_add_a_passkey_or_an_email(env: Env) -> None:
    stolen = passkey_sign_up(Authenticator())["session"]
    env.clock[0] += 6 * MIN
    refused = add_passkey(stolen, Authenticator())
    assert refused["http"] == 403 and refused["error"] == "REAUTH_REQUIRED"
    mail = call("POST", "/me/email", {"email": "ladron@correo.com", "password": PW}, session=stolen)
    assert mail["http"] == 403 and mail["error"] == "REAUTH_REQUIRED"


def test_a_reset_removes_a_passkey_the_thief_planted(env: Env) -> None:
    verified_account(env)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]  # he knows the password
    thief_phone = Authenticator()
    assert add_passkey(thief, thief_phone)["http"] == 200
    done = owner_resets()
    assert passkey_sign_in(thief_phone)["http"] == 401
    assert done["account"]["credentials"] == []
    assert call("GET", "/me", session=thief)["http"] == 401


def test_devices_are_listed_and_the_owner_removes_the_planted_one(env: Env) -> None:
    mine, theirs = Authenticator(), Authenticator()
    owner = passkey_sign_up(mine)["session"]
    assert add_passkey(owner, theirs)["http"] == 200  # planted with a session held for a moment
    thief = passkey_sign_in(theirs)["session"]
    listed = call("GET", "/me/devices", session=owner)
    assert listed["http"] == 200 and [d["id"] for d in listed["devices"]] == [mine.id, theirs.id]
    owner = passkey_sign_in(mine)["session"]  # a fresh proof right before removing
    gone = call("POST", "/me/devices/remove", {"id": theirs.id}, session=owner)
    assert gone["http"] == 200 and [c["id"] for c in gone["account"]["credentials"]] == [mine.id]
    assert call("GET", "/me", session=thief)["http"] == 401  # every other device is signed out
    assert call("GET", "/me", session=gone["session"])["http"] == 200
    assert passkey_sign_in(theirs)["http"] == 401
    assert call("POST", "/me/devices/remove", {"id": theirs.id}, session=gone["session"])["http"] == 404
    last = call("POST", "/me/devices/remove", {"id": mine.id}, session=gone["session"])
    assert last["http"] == 409 and last["error"] == "LAST_ACCESS"
    env.clock[0] += 6 * MIN
    stale = call("POST", "/me/devices/remove", {"id": mine.id}, session=gone["session"])
    assert stale["http"] == 403 and stale["error"] == "REAUTH_REQUIRED"
    assert call("GET", "/me/devices")["http"] == 401


# ---- 2. a sign-in in flight during a reset ----
def test_a_password_login_in_flight_during_a_reset_does_not_survive_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_account(env)
    real = accounts_routes.verify_password
    fired: list[bool] = []

    def slow(password: str, stored: str) -> bool:
        ok = real(password, stored)
        if not fired:
            fired.append(True)
            owner_resets()  # while the thief's scrypt runs
        return ok

    monkeypatch.setattr(accounts_routes, "verify_password", slow)
    thief = login(ANA, PW, ip="6.6.6.6")
    assert fired
    assert thief["http"] == 401 or call("GET", "/me", session=thief["session"])["http"] == 401


def test_a_passkey_login_in_flight_during_a_reset_does_not_survive_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_account(env)
    thief_phone = Authenticator()
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone)["http"] == 200
    real = accounts_routes.verify_assertion
    fired: list[bool] = []

    def slow(*args: Any) -> int:
        count = real(*args)
        if not fired:
            fired.append(True)
            owner_resets()
        return count

    monkeypatch.setattr(accounts_routes, "verify_assertion", slow)
    thief = passkey_sign_in(thief_phone)
    assert fired
    assert thief["http"] == 401 or call("GET", "/me", session=thief["session"])["http"] == 401


# ---- 3. a stranger spends the owner's recovery ----
def test_a_stranger_cannot_burn_the_code_in_the_owners_inbox(env: Env) -> None:
    verified_account(env)
    for i in range(3):
        assert call("POST", "/auth/password/forgot", {"email": ANA}, ip=f"7.7.7.{i}")["http"] == 202
    for _ in range(5):
        body = {"email": ANA, "code": "000000", "password": NEW_PW}
        assert call("POST", "/auth/password/reset", body, ip="7.7.7.9")["http"] == 400
    assert reset(ANA, mailer().last_code(ANA), NEW_PW)["http"] == 200


def test_a_stranger_cannot_spend_the_owners_reset_mails(env: Env) -> None:
    verified_account(env)
    for i in range(3):
        assert call("POST", "/auth/password/forgot", {"email": ANA}, ip=f"7.7.7.{i}")["http"] == 202
    assert call("POST", "/auth/password/forgot", {"email": ANA}, ip="1.2.3.4")["http"] == 202


def test_wrong_codes_are_still_capped_across_ips(env: Env) -> None:
    verified_account(env)
    assert forgot(ANA)["http"] == 202
    code = mailer().last_code(ANA)
    wrong = "000000" if code != "000000" else "111111"
    for i in range(10):
        body = {"email": ANA, "code": wrong, "password": NEW_PW}
        assert call("POST", "/auth/password/reset", body, ip=f"8.8.{i // 5}.{i}")["http"] == 400
    assert reset(ANA, code, NEW_PW)["http"] == 400  # the code is dead after ten wrong tries in total


def test_strangers_cannot_block_the_owners_sign_up(env: Env) -> None:
    for i in range(3):
        assert register(ANA, "contraseña del intruso", "Intruso", ip=f"6.6.6.{i}")["http"] == 202
    assert register(ANA, ip="1.2.3.4")["http"] == 202  # the owner's own sign-up still gets its mail
    assert mailer().sent[-1].to == ANA


def test_sign_up_mails_are_still_capped_per_inbox_and_ip(env: Env) -> None:
    answers = [register(f"ana+{i}@correo.com", ip="6.6.6.6")["http"] for i in range(4)]
    assert answers == [202] * 3 + [429]  # plus tags share the inbox's budget on one IP
    answers = [register(ANA, ip=f"6.6.7.{i}")["http"] for i in range(8)]
    assert answers == [202] * 7 + [429]  # ten sign-up mails per inbox an hour across IPs


# ---- 4. a stranger blocks the owner's login ----
def test_a_stranger_cannot_lock_the_owner_out_of_her_known_phone(env: Env) -> None:
    verified_account(env)
    first = login(ANA, PW, ip="1.2.3.4")
    assert first["http"] == 200 and first["device"]
    for i in range(5):
        assert login(ANA, f"adivinanza {i} xx", ip=f"7.7.7.{i}")["http"] == 401
    assert login(ANA, PW, ip="7.7.7.99")["http"] == 429  # an unknown phone is still limited by the email
    body = {"email": ANA, "password": PW, "device": first["device"]}
    again = call("POST", "/auth/email/login", body, ip="1.2.3.5")
    assert again["http"] == 200, again


def test_a_device_token_does_not_outlive_a_reset(env: Env) -> None:
    verified_account(env)
    thiefs = login(ANA, PW, ip="6.6.6.6")["device"]
    owner_resets()
    for i in range(5):
        assert login(ANA, f"adivinanza {i} xx", ip=f"7.7.7.{i}")["http"] == 401
    body = {"email": ANA, "password": NEW_PW, "device": thiefs}
    assert call("POST", "/auth/email/login", body, ip="6.6.6.6")["http"] == 429


# ---- 5. a cloned authenticator ----
def test_a_sign_count_back_to_zero_is_a_clone() -> None:
    phone = Authenticator()
    with pytest.raises(WebAuthnError, match="sign count"):
        assert_passkey(phone, stored_of(phone, 5), count=0)
    assert assert_passkey(phone, stored_of(phone, 0), count=0) == 0  # synced passkeys always report 0


# ---- 6. common passwords with ñ ----
@pytest.mark.parametrize("pw", ["contraseña123", "Contraseña12", "contraseña1"])
def test_common_spanish_passwords_with_enye_are_refused(env: Env, pw: str) -> None:
    assert register("debil@correo.com", pw, "D", ip="2.2.2.2")["http"] == 400
