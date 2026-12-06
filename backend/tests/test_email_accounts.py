"""Email and password accounts through `api.handler` on moto, with FakeMailer."""

import json
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up

from trato.adapters.accounts import sha256_hex
from trato.adapters.fakes import FakeMailer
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


def verify(email: str, pending_id: object, code: str | None = None) -> dict[str, Any]:
    code = mailer().last_code(email) if code is None else code
    return call("POST", "/auth/email/verify", {"email": email, "pendingId": pending_id, "code": code})


def resend(email: str, pending_id: object) -> dict[str, Any]:
    return call("POST", "/auth/email/resend", {"email": email, "pendingId": pending_id})


def forgot(email: str) -> dict[str, Any]:
    return call("POST", "/auth/password/forgot", {"email": email})


def reset(email: str, token: str, password: str) -> dict[str, Any]:
    """`token` is the one in the mailed link (FakeMailer keeps it as the mail's code)."""
    return call("POST", "/auth/password/reset", {"token": token, "password": password})


def login(email: str = ANA, password: str = PW, ip: str = "1.1.1.1") -> dict[str, Any]:
    return call("POST", "/auth/email/login", {"email": email, "password": password}, ip=ip)


def passkey_proof(phone: Authenticator) -> dict[str, Any]:
    """Adding an email needs a passkey the account already holds, asserted over a sign-in challenge."""
    opts = call("POST", "/auth/login/options")
    return {"challengeId": opts["challengeId"], "credential": phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)}


def verified_account(env: Env, email: str = ANA, password: str = PW) -> str:
    pending = register(email, password)
    assert pending["http"] == 202
    made = verify(email, pending.get("pendingId"))
    assert made["http"] == 200
    return str(made["session"])


def test_register_verify_sign_out_sign_in(env: Env) -> None:
    pending = register()
    assert pending["http"] == 202 and pending["sent"] is True and len(pending["pendingId"]) >= 16
    assert login()["http"] == 401  # nothing owns the email until it is confirmed
    made = verify(ANA, pending["pendingId"])
    assert made["http"] == 200 and made["account"]["email"] == "an***@correo.com"
    assert call("GET", "/me", session=made["session"])["account"]["displayName"] == "Ana"
    assert call("POST", "/auth/logout", session=made["session"])["http"] == 200
    assert call("GET", "/me", session=made["session"])["http"] == 401
    again = login(" ANA@Correo.com ")
    assert again["http"] == 200 and again["account"]["id"] == made["account"]["id"]


def test_wrong_and_expired_and_exhausted_codes(env: Env) -> None:
    pid = register()["pendingId"]
    real = mailer().last_code(ANA)
    wrong = "000000" if real != "000000" else "111111"
    for _ in range(5):
        assert verify(ANA, pid, wrong)["http"] == 400
    dead = verify(ANA, pid, real)  # the sixth try, even with the right code
    assert dead["http"] == 400 and dead["error"] == "CODE_INVALID"
    assert resend(ANA, pid) == {"sent": True, "http": 202}
    assert verify(ANA, pid)["http"] == 200  # a fresh code works


def test_expired_code(env: Env) -> None:
    pid = register()["pendingId"]
    env.clock[0] += 10 * 60 * 1000 + 1000
    assert verify(ANA, pid)["http"] == 400
    assert resend(ANA, pid)["http"] == 202
    assert verify(ANA, pid)["http"] == 200  # the record outlives its code: a new code revives it


def test_a_code_works_once(env: Env) -> None:
    pid = register()["pendingId"]
    code = mailer().last_code(ANA)
    assert verify(ANA, pid, code)["http"] == 200
    assert verify(ANA, pid, code)["http"] == 400


def test_taken_email_looks_like_a_new_one_and_changes_nothing(env: Env) -> None:
    verified_account(env)
    other = register(password="otra contraseña larga", name="Intruso")
    assert other["http"] == 202 and other["sent"] is True and len(other["pendingId"]) >= 16
    assert mailer().sent[-1].code == ""  # the owner gets a note, not a code
    assert verify(ANA, other["pendingId"], "123456")["http"] == 400  # the pendingId leads nowhere
    assert login(password="otra contraseña larga")["http"] == 401
    mine = login()
    assert mine["http"] == 200 and mine["account"]["displayName"] == "Ana"


def test_wrong_email_and_wrong_password_are_identical(env: Env) -> None:
    verified_account(env)
    no_account = login("nadie@correo.com", PW)
    bad_password = login(ANA, "mala contraseña larga")
    assert no_account == bad_password and bad_password["http"] == 401


def test_resend_and_forgot_answer_the_same_for_unknown_emails(env: Env) -> None:
    verified_account(env)
    for email in (ANA, "nadie@correo.com"):
        assert resend(email, "no-such-pending") == {"sent": True, "http": 202}
        assert forgot(email) == {"sent": True, "http": 202}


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
    pid = register()["pendingId"]
    assert [resend(ANA, pid)["http"] for _ in range(3)] == [202, 202, 429]
    assert len(mailer().sent) == 3
    env.clock[0] += 3600 * 1000
    assert resend(ANA, pid)["http"] == 202


def test_the_mail_limit_does_not_depend_on_the_account_existing(env: Env) -> None:
    codes = [forgot("nadie@correo.com")["http"] for _ in range(4)]
    assert codes == [202, 202, 202, 429]


def test_sign_up_and_reset_mails_have_separate_limits(env: Env) -> None:
    pid = register()["pendingId"]
    assert [resend(ANA, pid)["http"] for _ in range(3)] == [202, 202, 429]
    assert [forgot(ANA)["http"] for _ in range(4)] == [202, 202, 202, 429]
    sent = len(mailer().sent)
    assert register()["http"] == 429 and resend(ANA, pid)["http"] == 429 and forgot(ANA)["http"] == 429
    assert len(mailer().sent) == sent == 6


def test_forgot_and_reset_revoke_older_sessions_and_sign_in_here(env: Env) -> None:
    old = verified_account(env)
    other_device = login()["session"]
    assert forgot(ANA)["http"] == 202
    new_pw = "una contraseña nueva"
    done = reset(ANA, mailer().last_code(ANA), new_pw)
    assert done["http"] == 200
    for token in (old, other_device):
        assert call("GET", "/me", session=token)["http"] == 401
    assert call("GET", "/me", session=done["session"])["http"] == 200
    assert login()["http"] == 401 and login(password=new_pw)["http"] == 200


def test_a_reset_link_cannot_be_reused_or_guessed(env: Env) -> None:
    verified_account(env)
    call("POST", "/auth/password/forgot", {"email": ANA})
    token = mailer().last_code(ANA)
    body = {"token": token, "password": "una contraseña nueva"}
    assert call("POST", "/auth/password/reset", body)["http"] == 200
    assert call("POST", "/auth/password/reset", {**body, "password": "otra contraseña nueva"})["http"] == 400
    call("POST", "/auth/password/forgot", {"email": ANA})
    for _ in range(5):
        assert call("POST", "/auth/password/reset", {**body, "token": token[:-1] + "x"})["http"] == 400
    assert call("POST", "/auth/password/reset", {**body, "token": mailer().last_code(ANA)})["http"] == 200


def test_a_verify_code_does_not_open_a_reset(env: Env) -> None:
    register()
    assert reset(ANA, mailer().last_code(ANA), "una contraseña nueva")["http"] == 400
    assert login()["http"] == 401 and login(password="una contraseña nueva")["http"] == 401


def test_the_table_holds_no_secret_in_clear(env: Env) -> None:
    session = verified_account(env)
    call("POST", "/auth/password/forgot", {"email": ANA})
    code_a, code_b = mailer().sent[0].code, mailer().last_code(ANA)
    rows = [_plain(r) for r in env.store.db.scan(TableName="t")["Items"]]
    dump = json.dumps(rows, default=str)
    assert PW not in dump and session not in dump
    values = {str(v) for r in rows for v in r.values()}
    assert not {code_a, code_b} & values  # a code is only there as its hash
    assert f"RESET#{sha256_hex(code_b)}" in values
    hashes = [r["passwordHash"] for r in rows if "passwordHash" in r]
    assert len(hashes) == 1 and hashes[0].startswith("scrypt$")


def test_a_passkey_account_adds_email_and_password_and_signs_in_either_way(env: Env) -> None:
    phone = Authenticator()
    made = sign_up(env, phone, "Beto")
    session = made["session"]
    assert made["account"]["email"] is None
    body = {"email": "beto@correo.com", "password": PW, "proof": passkey_proof(phone)}
    pending = call("POST", "/me/email", body, session=session)
    assert pending["http"] == 202 and pending["sent"] is True
    assert login("beto@correo.com")["http"] == 401  # not confirmed yet
    assert call("POST", "/me/email", body)["http"] == 401  # signed-in only
    confirmed = verify("beto@correo.com", pending["pendingId"])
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
    phone = Authenticator()
    session = sign_up(env, phone, "Beto")["session"]
    body = {"email": ANA, "password": "otra contraseña larga", "proof": passkey_proof(phone)}
    assert call("POST", "/me/email", body, session=session)["http"] == 202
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


# ---- review of PR #28: only a verified email owns an address ----
VIC, ATTACKER_PW, VICTIM_PW = "vic@correo.com", "contraseña del atacante", "contraseña de la víctima"


def test_a_pre_claimed_registration_does_not_keep_the_attackers_password(env: Env) -> None:
    assert register(VIC, ATTACKER_PW, "Intruso", ip="6.6.6.6")["http"] == 202  # never verified
    mine = register(VIC, VICTIM_PW, "Vic")
    assert mine["http"] == 202
    assert resend(VIC, mine.get("pendingId"))["http"] == 202
    made = verify(VIC, mine.get("pendingId"))
    assert made["http"] == 200 and made["account"]["displayName"] == "Vic"
    assert login(VIC, ATTACKER_PW, ip="6.6.6.6")["http"] == 401
    again = login(VIC, VICTIM_PW)
    assert again["http"] == 200 and again["account"]["id"] == made["account"]["id"]
    rows = [_plain(r) for r in env.store.db.scan(TableName="t")["Items"]]
    assert [r["accountId"] for r in rows if r["pk"] == f"EMAIL#{VIC}"] == [made["account"]["id"]]


def test_a_code_mailed_for_the_attackers_pending_record_opens_nothing(env: Env) -> None:
    attacker = register(VIC, ATTACKER_PW, "Intruso", ip="6.6.6.6")
    attackers_code = mailer().last_code(VIC)  # it sits in the victim's inbox
    mine = register(VIC, VICTIM_PW, "Vic")
    assert verify(VIC, mine["pendingId"], attackers_code)["http"] == 400
    assert verify(VIC, attacker["pendingId"], "000000" if attackers_code != "000000" else "111111")["http"] == 400
    assert login(VIC, ATTACKER_PW, ip="6.6.6.6")["http"] == 401


def test_re_registering_between_register_and_verify_does_not_swap_the_password(env: Env) -> None:
    mine = register(VIC, VICTIM_PW, "Vic")
    my_code = mailer().last_code(VIC)
    assert register(VIC, ATTACKER_PW, "Intruso", ip="6.6.6.6")["http"] == 202
    made = verify(VIC, mine["pendingId"], my_code)
    assert made["http"] == 200 and made["account"]["displayName"] == "Vic"
    assert login(VIC, ATTACKER_PW, ip="6.6.6.6")["http"] == 401
    assert login(VIC, VICTIM_PW)["account"]["id"] == made["account"]["id"]


def test_an_email_attached_to_an_attackers_passkey_account_is_not_the_victims_way_in(env: Env) -> None:
    phone = Authenticator()
    attacker = sign_up(env, phone, "Intruso")
    body = {"email": VIC, "password": ATTACKER_PW, "proof": passkey_proof(phone)}
    attached = call("POST", "/me/email", body, session=attacker["session"])
    assert attached["http"] == 202  # never verified
    assert forgot(VIC)["http"] == 202
    assert reset(VIC, mailer().last_code(VIC), VICTIM_PW)["http"] == 400  # nothing owns the email: no reset
    pending = register(VIC, VICTIM_PW, "Vic")
    made = verify(VIC, pending.get("pendingId"))
    assert made["http"] == 200 and made["account"]["id"] != attacker["account"]["id"]
    assert made["account"]["credentials"] == []  # no passkey of the attacker on the victim's account
    opts = call("POST", "/auth/login/options")
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)
    by_passkey = call("POST", "/auth/login/verify", {"challengeId": opts["challengeId"], "credential": cred})
    assert by_passkey["http"] == 200 and by_passkey["account"]["id"] == attacker["account"]["id"]
    assert by_passkey["account"]["email"] is None
    assert login(VIC, ATTACKER_PW, ip="6.6.6.6")["http"] == 401
    assert login(VIC, VICTIM_PW)["account"]["id"] == made["account"]["id"]


def test_registered_unverified_and_wrong_password_and_unknown_logins_are_identical(env: Env) -> None:
    verified_account(env)
    register(VIC, VICTIM_PW, "Vic")  # the password this caller chose, on an email nobody verified
    unverified = login(VIC, VICTIM_PW, ip="2.2.2.2")
    wrong_password = login(ANA, "mala contraseña larga", ip="3.3.3.3")
    unknown = login("nadie@correo.com", VICTIM_PW, ip="4.4.4.4")
    assert unverified == wrong_password == unknown and unknown["http"] == 401


def sends(request: Any) -> int:
    before = len(mailer().sent)
    assert request()["http"] == 202
    return len(mailer().sent) - before


def test_each_request_sends_one_mail_whether_or_not_the_email_exists(env: Env) -> None:
    verified_account(env)
    new = "nueva@correo.com"
    assert sends(lambda: register(new)) == sends(lambda: register(ANA)) == 1
    assert sends(lambda: forgot(new)) == sends(lambda: forgot(ANA)) == 1
    pid = register("otra@correo.com")["pendingId"]
    assert sends(lambda: resend("otra@correo.com", pid)) == 1
    env.clock[0] += 3600 * 1000  # a fresh mail window for each email
    assert sends(lambda: resend(new, "no-such-pending")) == sends(lambda: resend(ANA, "no-such-pending")) == 0


# ---- second review of PR #28 ----
def test_resend_does_the_same_for_owned_pending_only_and_unknown_emails(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    from trato.adapters import passwords

    verified_account(env)
    register(VIC, VICTIM_PW, "Vic")  # a pending record nobody confirmed
    calls: list[int] = []
    real = passwords._scrypt
    monkeypatch.setattr(passwords, "_scrypt", lambda *a: calls.append(1) or real(*a))
    seen = []
    for email in (ANA, VIC, "nadie@correo.com"):
        before_scrypt, before_mail = len(calls), len(mailer().sent)
        made = register(email, "otra contraseña larga", "Otro")
        after_register = len(mailer().sent)
        again = resend(email, made["pendingId"])
        mails = (after_register - before_mail, len(mailer().sent) - after_register)
        seen.append((made["http"], sorted(made), again, len(calls) - before_scrypt, mails))
    want = (202, ["http", "pendingId", "sent"], {"sent": True, "http": 202}, 1, (1, 1))
    assert seen[0] == seen[1] == seen[2] == want


def test_a_pending_record_for_an_owned_email_verifies_to_409(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from trato.handlers import accounts_routes

    verified_account(env)
    monkeypatch.setattr(accounts_routes, "new_code", lambda: "123456")
    made = register(ANA, "otra contraseña larga", "Intruso")
    assert mailer().sent[-1].code == ""  # the owner got the note, not this code
    assert verify(ANA, made["pendingId"], "123456")["http"] == 409
    assert login(password="otra contraseña larga")["http"] == 401 and login()["http"] == 200


def test_strangers_registering_the_owners_email_do_not_block_the_owners_reset(env: Env) -> None:
    verified_account(env)
    env.clock[0] += 3600 * 1000  # a fresh hour, all of it for the strangers
    assert [register(ANA, ATTACKER_PW, "Intruso", ip=f"6.6.6.{i}")["http"] for i in range(11)] == [202] * 10 + [429]
    assert forgot(ANA)["http"] == 202
    assert mailer().sent[-1].code != ""
    assert reset(ANA, mailer().last_code(ANA), VICTIM_PW)["http"] == 200


def test_plus_tags_share_their_inboxs_mail_limit(env: Env) -> None:
    for i in range(30):
        register(f"ana+{i}@correo.com", ip=f"5.5.{i}.1")
    into_ana = [m.to for m in mailer().sent if m.to.startswith("ana+") and m.to.endswith("@correo.com")]
    assert into_ana == [f"ana+{i}@correo.com" for i in range(10)]  # sent as typed
    assert register(" ANA@Correo.com ", ip="5.5.99.1")["http"] == 429
    env.clock[0] += 3600 * 1000
    assert register("ana+30@correo.com", ip="5.5.99.1")["http"] == 202


def test_one_ip_sends_at_most_ten_mails_an_hour(env: Env) -> None:
    for ip in ("7.7.7.7", ""):  # a request without an IP counts under one fixed key
        answers = [register(f"r{i}{ip}@correo.com", ip=ip)["http"] for i in range(6)]
        answers += [
            call("POST", "/auth/password/forgot", {"email": f"f{i}{ip}@correo.com"}, ip=ip)["http"] for i in range(6)
        ]
        assert answers == [202] * 10 + [429] * 2
    assert len(mailer().sent) == 20
    assert register("otra@correo.com", ip="8.8.8.8")["http"] == 202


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


def test_an_unknown_email_still_pays_for_one_scrypt(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from trato.adapters import passwords

    verified_account(env)
    calls: list[int] = []
    real = passwords._scrypt
    monkeypatch.setattr(passwords, "_scrypt", lambda *a: calls.append(1) or real(*a))
    login("nadie@correo.com", PW)
    unknown = len(calls)
    login(ANA, "mala contraseña larga")
    assert unknown == len(calls) - unknown == 1


def test_linking_an_email_needs_a_free_email_and_an_account_without_one(env: Env) -> None:
    from trato.adapters.accounts import AccountConflict
    from trato.adapters.email_accounts import ExistingAccount, NewAccount, Pending

    store = wiring.get().email
    first = sign_up(env, Authenticator(), "Uno")["account"]["id"]
    second = sign_up(env, Authenticator(), "Dos")["account"]["id"]
    store.link(VIC, Pending("scrypt$h1", ExistingAccount(first)), first, 1)
    with pytest.raises(AccountConflict):
        store.link(VIC, Pending("scrypt$h2", ExistingAccount(second)), second, 2)  # the email has an owner
    with pytest.raises(AccountConflict):
        store.link(VIC, Pending("scrypt$h3", NewAccount("Tres")), "tres", 3)
    with pytest.raises(AccountConflict):
        store.link("otro@correo.com", Pending("scrypt$h4", ExistingAccount(first)), first, 4)  # it has an email
    row = store.get(VIC)
    assert row is not None and (row.account_id, row.password_hash) == (first, "scrypt$h1")
    assert store.get("otro@correo.com") is None
    assert wiring.get().accounts.get(second) is not None and wiring.get().accounts.get("tres") is None


def test_no_code_outlives_its_pending_record(env: Env) -> None:
    pid = register()["pendingId"]
    env.clock[0] += (24 * 3600 - 1) * 1000
    assert resend(ANA, pid)["http"] == 202  # a code mailed one second before the record ends
    env.clock[0] += 301 * 1000  # 300 s past the record's 24 h, inside the code's own 10 minutes
    assert verify(ANA, pid)["http"] == 400
    assert login()["http"] == 401
