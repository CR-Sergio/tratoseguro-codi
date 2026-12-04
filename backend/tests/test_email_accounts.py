"""Email and password accounts through `api.handler` on moto, with FakeMailer."""

import json
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up

from trato.adapters.fakes import FakeMailer
from trato.adapters.passwords import code_hash
from trato.adapters.store import _plain
from trato.handlers import api, wiring

PW = "una contraseña larga"
ANA = "ana@correo.com"


def call(
    method: str, path: str, body: dict[str, Any] | None = None, session: str = "", ip: str = "1.1.1.1"
) -> dict[str, Any]:
    event = {
        "requestContext": {"http": {"method": method, "sourceIp": ip}},
        "rawPath": path,
        "headers": {"x-trato-session": session} if session else {},
        "body": json.dumps(body or {}),
    }
    r = api.handler(event)
    return {**json.loads(r["body"]), "http": r["statusCode"]}


def mailer() -> FakeMailer:
    m = wiring.get().mailer
    assert isinstance(m, FakeMailer)
    return m


def register(email: str = ANA, password: str = PW, name: str = "Ana", ip: str = "1.1.1.1") -> dict[str, Any]:
    return call("POST", "/auth/email/register", {"email": email, "password": password, "displayName": name}, ip=ip)


def verify(email: str = ANA, code: str | None = None) -> dict[str, Any]:
    code = mailer().last_code(email) if code is None else code
    return call("POST", "/auth/email/verify", {"email": email, "code": code})


def login(email: str = ANA, password: str = PW, ip: str = "1.1.1.1") -> dict[str, Any]:
    return call("POST", "/auth/email/login", {"email": email, "password": password}, ip=ip)


def verified_account(env: Env) -> str:
    assert register()["http"] == 202
    made = verify()
    assert made["http"] == 200
    return str(made["session"])


def test_register_verify_sign_out_sign_in(env: Env) -> None:
    assert register() == {"sent": True, "http": 202}
    assert login()["http"] == 403  # right password, email not confirmed yet
    made = verify()
    assert made["http"] == 200 and made["account"]["email"] == "an***@correo.com"
    assert call("GET", "/me", session=made["session"])["account"]["displayName"] == "Ana"
    assert call("POST", "/auth/logout", session=made["session"])["http"] == 200
    assert call("GET", "/me", session=made["session"])["http"] == 401
    again = login(" ANA@Correo.com ")
    assert again["http"] == 200 and again["account"]["id"] == made["account"]["id"]


def test_wrong_and_expired_and_exhausted_codes(env: Env) -> None:
    register()
    real = mailer().last_code(ANA)
    wrong = "000000" if real != "000000" else "111111"
    for _ in range(5):
        assert verify(code=wrong)["http"] == 400
    dead = verify(code=real)  # the sixth try, even with the right code
    assert dead["http"] == 400 and dead["error"] == "CODE_INVALID"
    assert call("POST", "/auth/email/resend", {"email": ANA})["http"] == 202
    assert verify()["http"] == 200  # a fresh code works


def test_expired_code(env: Env) -> None:
    register()
    code = mailer().last_code(ANA)
    env.clock[0] += 10 * 60 * 1000 + 1000
    assert verify(code=code)["http"] == 400


def test_a_code_works_once(env: Env) -> None:
    register()
    code = mailer().last_code(ANA)
    assert verify(code=code)["http"] == 200
    assert verify(code=code)["http"] == 400


def test_taken_email_looks_like_a_new_one_and_changes_nothing(env: Env) -> None:
    verified_account(env)
    before = [m for m in mailer().sent]
    other = register(password="otra contraseña larga", name="Intruso")
    assert other == {"sent": True, "http": 202}
    assert len(mailer().sent) == len(before)  # no new code to the owner either
    assert login(password="otra contraseña larga")["http"] == 401
    mine = login()
    assert mine["http"] == 200 and mine["account"]["displayName"] == "Ana"


def test_wrong_email_and_wrong_password_are_identical(env: Env) -> None:
    verified_account(env)
    no_account = login("nadie@correo.com", PW)
    bad_password = login(ANA, "mala contraseña larga")
    assert no_account == bad_password and bad_password["http"] == 401


def test_unverified_is_said_only_after_the_right_password(env: Env) -> None:
    register()
    assert login(password="mala contraseña larga")["http"] == 401
    assert login()["error"] == "EMAIL_NOT_VERIFIED"


def test_resend_and_forgot_answer_the_same_for_unknown_emails(env: Env) -> None:
    verified_account(env)
    sent = len(mailer().sent)
    for path in ("/auth/email/resend", "/auth/password/forgot"):
        assert call("POST", path, {"email": "nadie@correo.com"}) == {"sent": True, "http": 202}
    assert len(mailer().sent) == sent  # resend skips verified accounts; nobody to reset


def test_password_rules_at_the_door(env: Env) -> None:
    assert register(password="corta")["http"] == 400
    assert register(email="no-es-correo")["http"] == 400
    assert register(password=ANA)["http"] == 400
    assert mailer().sent == []


def test_per_email_login_limit(env: Env) -> None:
    verified_account(env)
    for i in range(5):
        assert login(password=f"mala contraseña {i}", ip=f"9.9.9.{i}")["http"] == 401
    assert login(ip="9.9.9.99")["http"] == 429  # even the right password, until the window passes
    env.clock[0] += 15 * 60 * 1000
    assert login(ip="9.9.9.99")["http"] == 200


def test_a_right_login_does_not_use_up_the_limit(env: Env) -> None:
    verified_account(env)
    for _ in range(8):
        assert login()["http"] == 200


def test_per_ip_login_limit(env: Env) -> None:
    for i in range(20):
        assert login(f"x{i}@correo.com", ip="7.7.7.7")["http"] == 401
    assert login("otro@correo.com", ip="7.7.7.7")["http"] == 429
    assert login("otro@correo.com", ip="8.8.8.8")["http"] == 401


def test_three_code_mails_per_email_per_hour(env: Env) -> None:
    register()
    assert [call("POST", "/auth/email/resend", {"email": ANA})["http"] for _ in range(3)] == [202, 202, 429]
    assert len(mailer().sent) == 3
    env.clock[0] += 3600 * 1000
    assert call("POST", "/auth/email/resend", {"email": ANA})["http"] == 202


def test_the_mail_limit_does_not_depend_on_the_account_existing(env: Env) -> None:
    codes = [call("POST", "/auth/password/forgot", {"email": "nadie@correo.com"})["http"] for _ in range(4)]
    assert codes == [202, 202, 202, 429]


def test_forgot_and_reset_revoke_older_sessions_and_sign_in_here(env: Env) -> None:
    old = verified_account(env)
    other_device = login()["session"]
    assert call("POST", "/auth/password/forgot", {"email": ANA})["http"] == 202
    code = mailer().last_code(ANA)
    new_pw = "una contraseña nueva"
    reset = call("POST", "/auth/password/reset", {"email": ANA, "code": code, "password": new_pw})
    assert reset["http"] == 200
    for token in (old, other_device):
        assert call("GET", "/me", session=token)["http"] == 401
    assert call("GET", "/me", session=reset["session"])["http"] == 200
    assert login()["http"] == 401 and login(password=new_pw)["http"] == 200


def test_a_reset_code_cannot_be_reused_or_guessed(env: Env) -> None:
    verified_account(env)
    call("POST", "/auth/password/forgot", {"email": ANA})
    code = mailer().last_code(ANA)
    body = {"email": ANA, "code": code, "password": "una contraseña nueva"}
    assert call("POST", "/auth/password/reset", body)["http"] == 200
    assert call("POST", "/auth/password/reset", {**body, "password": "otra contraseña nueva"})["http"] == 400
    call("POST", "/auth/password/forgot", {"email": ANA})
    for _ in range(5):
        assert call("POST", "/auth/password/reset", {**body, "code": "000000x"})["http"] == 400
    assert call("POST", "/auth/password/reset", {**body, "code": mailer().last_code(ANA)})["http"] == 400


def test_a_verify_code_does_not_open_a_reset(env: Env) -> None:
    register()
    code = mailer().last_code(ANA)
    body = {"email": ANA, "code": code, "password": "una contraseña nueva"}
    assert call("POST", "/auth/password/reset", body)["http"] == 400
    assert login()["http"] == 403  # still the old password, still unverified


def test_the_table_holds_no_secret_in_clear(env: Env) -> None:
    session = verified_account(env)
    call("POST", "/auth/password/forgot", {"email": ANA})
    code_a, code_b = mailer().sent[0].code, mailer().last_code(ANA)
    rows = [_plain(r) for r in env.store.db.scan(TableName="t")["Items"]]
    dump = json.dumps(rows, default=str)
    assert PW not in dump and session not in dump
    values = {str(v) for r in rows for v in r.values()}
    assert not {code_a, code_b} & values  # a code is only there as its hash
    assert {code_hash(ANA, code_b)} <= values
    hashes = [r["passwordHash"] for r in rows if "passwordHash" in r]
    assert len(hashes) == 1 and hashes[0].startswith("scrypt$")


def test_a_passkey_account_adds_email_and_password_and_signs_in_either_way(env: Env) -> None:
    phone = Authenticator()
    made = sign_up(env, phone, "Beto")
    session = made["session"]
    assert made["account"]["email"] is None
    body = {"email": "beto@correo.com", "password": PW}
    assert call("POST", "/me/email", body, session=session) == {"sent": True, "http": 202}
    assert login("beto@correo.com")["http"] == 403  # not confirmed yet
    assert call("POST", "/me/email", body)["http"] == 401  # signed-in only
    confirmed = verify("beto@correo.com")
    assert confirmed["http"] == 200 and confirmed["account"]["id"] == made["account"]["id"]
    assert call("POST", "/me/email", body, session=session)["http"] == 409  # one email per account
    by_password = login("beto@correo.com")
    assert by_password["http"] == 200 and by_password["account"]["id"] == made["account"]["id"]
    assert len(by_password["account"]["credentials"]) == 1
    opts = call("POST", "/auth/login/options")
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)
    by_passkey = call("POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": cred})
    assert by_passkey["http"] == 200 and by_passkey["account"]["id"] == made["account"]["id"]


def test_adding_a_taken_email_to_a_passkey_account_looks_the_same(env: Env) -> None:
    verified_account(env)
    session = sign_up(env, Authenticator(), "Beto")["session"]
    assert (
        call("POST", "/me/email", {"email": ANA, "password": "otra contraseña larga"}, session=session)["http"] == 202
    )
    assert login(password="otra contraseña larga")["http"] == 401


def test_sessions_of_a_passkey_account_are_revoked_by_the_index(env: Env) -> None:
    session = verified_account(env)
    account_id = call("GET", "/me", session=session)["account"]["id"]
    wiring.get().accounts.end_all_sessions(account_id)
    assert call("GET", "/me", session=session)["http"] == 401
    keys = [_plain(r)["sk"] for r in env.store.db.scan(TableName="t")["Items"]]
    assert not [k for k in keys if k.startswith("SESSION#")]


def test_malformed_bodies_are_refused_not_crashed(env: Env) -> None:
    for body in ({}, {"email": 5, "password": [], "code": {}}, {"email": ANA, "code": 123456}):
        for path in ("/auth/email/verify", "/auth/email/login", "/auth/password/reset", "/auth/email/register"):
            assert call("POST", path, body)["http"] in (400, 401)


@pytest.mark.parametrize("path", ["/auth/email/login", "/auth/email/verify"])
def test_get_is_not_a_route(env: Env, path: str) -> None:
    assert call("GET", path)["http"] == 404


def test_a_session_without_its_index_row_is_refused(env: Env) -> None:
    from trato.adapters.accounts import sha256_hex
    from trato.adapters.store import _item

    session = verified_account(env)
    account_id = call("GET", "/me", session=session)["account"]["id"]
    stray = "a-session-written-without-its-index"
    row = {"pk": f"SESSION#{sha256_hex(stray)}", "sk": "META", "accountId": account_id, "ttl": env.now_s() + 3600}
    env.store.db.put_item(TableName="t", Item=_item(row))
    assert call("GET", "/me", session=stray)["http"] == 401
    assert call("GET", "/me", session=session)["http"] == 200
