"""B-3: account recovery locks a thief out, and a stranger cannot lock the owner out.
Design: docs/design/account-recovery.md. Each test up to "round 3" failed on 521e4f4; each one after it failed
on da44618 (the adversarial review of round 2)."""

import re
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP
from test_email_accounts import PW, call, forgot, login, mailer, register, reset, verified_account, verify
from test_webauthn import login as assert_passkey
from test_webauthn import stored_of

from trato.adapters.accounts import AccountStore
from trato.adapters.email_accounts import EmailStore
from trato.adapters.webauthn import WebAuthnError
from trato.handlers import accounts_routes, wiring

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


# ---- round 3: the review of round 2 ----
THIEF = "ladron@correo.com"


def fresh_sign_in(phone: Authenticator) -> str:
    r = passkey_sign_in(phone)
    assert r["http"] == 200, r
    return str(r["session"])


def account_id(session: str) -> str:
    return str(call("GET", "/me", session=session)["account"]["id"])


# 1. a thief's own mailbox cannot remove the owner's older passkeys
def test_a_reset_through_a_newer_mailbox_keeps_the_owners_older_passkeys(env: Env) -> None:
    owner_phone = Authenticator()
    stolen = passkey_sign_up(owner_phone, "Ana")["session"]  # held for a moment, while fresh
    pending = call("POST", "/me/email", {"email": THIEF, "password": PW}, session=stolen, ip="6.6.6.6")
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 200
    assert call("POST", "/auth/password/forgot", {"email": THIEF}, ip="6.6.6.6")["http"] == 202
    taken = reset(THIEF, mailer().last_code(THIEF), NEW_PW)
    assert taken["http"] == 200
    assert [c["id"] for c in taken["account"]["credentials"]] == [owner_phone.id]
    owner = fresh_sign_in(owner_phone)  # she still gets in
    me = call("GET", "/me", session=owner)["account"]
    assert me["email"] == "la***@correo.com" and isinstance(me["emailAt"], int)
    gone = call("POST", "/me/email/remove", {}, session=owner)  # and throws his email and password out
    assert gone["http"] == 200 and gone["account"]["email"] is None
    assert mailer().sent[-1].to == THIEF  # the old address hears about it
    assert call("GET", "/me", session=taken["session"])["http"] == 401
    assert login(THIEF, NEW_PW, ip="6.6.6.6")["http"] == 401
    assert call("GET", "/me", session=gone["session"])["http"] == 200


def test_a_reset_still_removes_passkeys_added_after_the_email(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    pending = call("POST", "/me/email", {"email": ANA, "password": PW}, session=owner)
    assert verify(ANA, pending["pendingId"])["http"] == 200
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone)["http"] == 200
    done = owner_resets()
    assert [c["id"] for c in done["account"]["credentials"]] == [owner_phone.id]
    assert passkey_sign_in(thief_phone)["http"] == 401 and passkey_sign_in(owner_phone)["http"] == 200


def test_the_email_is_removed_only_with_a_fresh_session_and_never_as_the_last_way_in(env: Env) -> None:
    session = verified_account(env)
    other = login(ANA, PW, ip="2.2.2.2")["session"]
    last = call("POST", "/me/email/remove", {}, session=session)
    assert last["http"] == 409 and last["error"] == "LAST_ACCESS"
    phone = Authenticator()
    assert add_passkey(session, phone)["http"] == 200
    env.clock[0] += 6 * MIN
    stale = call("POST", "/me/email/remove", {}, session=session)
    assert stale["http"] == 403 and stale["error"] == "REAUTH_REQUIRED"
    gone = call("POST", "/me/email/remove", {}, session=fresh_sign_in(phone))
    assert gone["http"] == 200 and gone["account"]["email"] is None
    assert call("GET", "/me", session=other)["http"] == 401
    assert login(ANA, PW)["http"] == 401
    assert call("POST", "/me/email/remove", {}, session=gone["session"])["http"] == 404


def test_the_email_is_replaced_through_the_new_mailbox(env: Env) -> None:
    session = verified_account(env)
    old_session = login(ANA, PW, ip="2.2.2.2")["session"]
    new = "ana.nueva@correo.com"
    pending = call("POST", "/me/email/change", {"email": new, "password": NEW_PW}, session=session)
    assert pending["http"] == 202
    assert login(new, NEW_PW)["http"] == 401  # not until the new inbox confirms
    done = verify(new, pending["pendingId"])
    assert done["http"] == 200 and done["account"]["email"] == "an***@correo.com"
    assert mailer().sent[-1].to == ANA  # the old address hears about it
    assert login(ANA, PW)["http"] == 401 and login(new, NEW_PW)["http"] == 200
    assert call("GET", "/me", session=old_session)["http"] == 401
    env.clock[0] += 6 * MIN
    stale = call("POST", "/me/email/change", {"email": THIEF, "password": PW}, session=done["session"])
    assert stale["http"] == 403


# 2. pending work of a signed-in account dies with its epoch
def test_a_pending_email_from_before_a_passkey_removal_cannot_be_verified(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    stolen = passkey_sign_up(owner_phone, "Ana")["session"]
    assert add_passkey(stolen, thief_phone)["http"] == 200
    pending = call("POST", "/me/email", {"email": THIEF, "password": PW}, session=stolen, ip="6.6.6.6")
    assert pending["http"] == 202
    gone = call("POST", "/me/devices/remove", {"id": thief_phone.id}, session=fresh_sign_in(owner_phone))
    assert gone["http"] == 200
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 400
    env.clock[0] += 60 * MIN
    call("POST", "/auth/email/resend", {"email": THIEF, "pendingId": pending["pendingId"]}, ip="6.6.6.7")
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 400
    assert call("GET", "/me", session=gone["session"])["account"]["email"] is None


def test_a_pending_email_change_from_before_a_reset_cannot_be_verified(env: Env) -> None:
    verified_account(env)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]  # he knows the password
    pending = call("POST", "/me/email/change", {"email": THIEF, "password": PW}, session=thief, ip="6.6.6.6")
    assert pending["http"] == 202
    owner_resets()
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 400
    assert login(ANA, NEW_PW)["http"] == 200 and login(THIEF, PW, ip="6.6.6.6")["http"] == 401


def test_a_passkey_challenge_from_before_the_epoch_moved_is_refused(env: Env) -> None:
    mine, other = Authenticator(), Authenticator()
    owner = passkey_sign_up(mine, "Ana")["session"]
    assert add_passkey(owner, other)["http"] == 200
    opts = call("POST", "/me/devices/options", session=owner)
    gone = call("POST", "/me/devices/remove", {"id": other.id}, session=owner)
    assert gone["http"] == 200
    cred = Authenticator().create(opts["publicKey"]["challenge"], ORIGIN, RP)
    late = call("POST", "/me/devices/verify", {"challengeId": opts["challengeId"], "credential": cred},
                session=gone["session"])  # fmt: skip
    assert late["http"] == 400 and late["error"] == "CHALLENGE_INVALID"


# 3. a passkey added while a reset runs does not survive it
def test_a_passkey_added_in_flight_during_a_reset_does_not_survive_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_account(env)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    real, fired = accounts_routes.verify_registration, []

    def slow(*args: Any) -> Any:
        made = real(*args)
        if not fired:
            fired.append(True)
            owner_resets()  # while the thief's /me/devices/verify runs
        return made

    monkeypatch.setattr(accounts_routes, "verify_registration", slow)
    thief_phone = Authenticator()
    assert add_passkey(thief, thief_phone)["http"] in (401, 409)
    assert fired and passkey_sign_in(thief_phone)["http"] == 401
    assert wiring.get().accounts.account_for_credential(thief_phone.id) is None


# 4. the reset mail is a link nobody can guess, so a stranger has nothing to burn
def test_the_reset_mail_carries_a_one_hour_link_and_no_code(env: Env) -> None:
    verified_account(env)
    assert forgot(ANA)["http"] == 202
    mail = mailer().sent[-1]
    assert len(mail.code) >= 40 and f"http://localhost:8787/#/restablecer/{mail.code}" in mail.body
    assert not re.search(r"\d{6}", mail.subject + mail.body.replace(mail.code, ""))
    env.clock[0] += 3601 * 1000
    late = reset(ANA, mail.code, NEW_PW)
    assert late["http"] == 400 and late["error"] == "LINK_INVALID"


def test_strangers_guesses_burn_nothing(env: Env) -> None:
    verified_account(env)
    assert forgot(ANA)["http"] == 202
    link = mailer().last_code(ANA)
    for i in range(60):
        for body in (
            {"token": f"{i:x}" * 43, "password": NEW_PW},
            {"email": ANA, "code": f"{i:06d}", "password": NEW_PW},
        ):
            assert call("POST", "/auth/password/reset", body, ip=f"9.9.{i % 6}.1")["http"] == 400
    assert reset(ANA, link, NEW_PW)["http"] == 200


def test_strangers_spending_the_reset_mails_never_strand_the_owner(env: Env) -> None:
    verified_account(env)
    for email in (ANA, "nadie@correo.com"):  # the same answers and mails whether or not the email has an account
        before = len(mailer().sent)
        for i in range(12):
            assert call("POST", "/auth/password/forgot", {"email": email}, ip=f"9.9.8.{i // 3}")["http"] == 202
        assert len(mailer().sent) - before == 10
        assert forgot(email) == {"sent": True, "http": 202}
        assert len(mailer().sent) - before == 10  # the inbox already holds ten links
    links = [m.code for m in mailer().sent if m.to == ANA and len(m.code) > 6]
    assert len(links) == 10
    assert reset(ANA, links[0], NEW_PW)["http"] == 200  # any link she received works
    assert reset(ANA, links[-1], "una tercera contraseña")["http"] == 400  # and once one is used, the rest die


# 5. each guard has a test that fails without it
def test_a_synced_passkey_sign_in_in_flight_during_a_reset_does_not_survive_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_account(env)
    phone = Authenticator()
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], phone)["http"] == 200
    real, fired = accounts_routes.verify_assertion, []

    def slow(*args: Any) -> int:
        count = real(*args)
        if not fired:
            fired.append(True)
            owner_resets()
        return count

    monkeypatch.setattr(accounts_routes, "verify_assertion", slow)
    thief = passkey_sign_in(phone, count=0)  # synced passkeys always report 0: no count to compare-and-set
    assert fired
    assert thief["http"] == 401 or call("GET", "/me", session=thief["session"])["http"] == 401


def test_another_accounts_device_token_does_not_lift_the_email_limit(env: Env) -> None:
    verified_account(env)
    verified_account(env, "eve@correo.com")
    answers = []
    for i in range(8):
        eves = login("eve@correo.com", PW, ip=f"6.6.{i}.1")["device"]
        body = {"email": ANA, "password": f"adivinanza {i} xx", "device": eves}
        answers.append(call("POST", "/auth/email/login", body, ip=f"6.6.{i}.2")["http"])
    assert answers == [401] * 5 + [429] * 3


def test_a_reset_retries_when_a_passkey_lands_between_its_read_and_its_write(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = verified_account(env)
    thief_phone, real, fired = Authenticator(), EmailStore.reset, []

    def racing(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            assert add_passkey(session, thief_phone)["http"] == 200  # commits after the reset read the account
        real(self, *args)

    monkeypatch.setattr(EmailStore, "reset", racing)
    done = owner_resets()
    assert fired and done["account"]["credentials"] == []
    assert wiring.get().accounts.account_for_credential(thief_phone.id) is None  # no index row left behind


def test_two_removals_racing_cannot_leave_an_account_without_a_way_in(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second, third = Authenticator(), Authenticator(), Authenticator()
    owner = passkey_sign_up(first, "Ana")["session"]
    assert add_passkey(owner, second)["http"] == 200 and add_passkey(owner, third)["http"] == 200
    owner = call("POST", "/me/devices/remove", {"id": third.id}, session=owner)["session"]  # the account has an epoch
    stale = wiring.get().accounts.get(account_id(owner))
    assert stale is not None
    real, fired = AccountStore.remove_credential, []

    def racing(self: AccountStore, account: Any, cred_id: str, epoch: str) -> None:
        if not fired:
            fired.append(True)
            real(self, stale, second.id, "another-epoch")  # the other removal wins first
        real(self, account, cred_id, epoch)

    monkeypatch.setattr(AccountStore, "remove_credential", racing)
    lost = call("POST", "/me/devices/remove", {"id": first.id}, session=owner)
    assert lost["http"] == 409
    assert passkey_sign_in(first)["http"] == 200


@pytest.mark.parametrize("first", ["email", "passkey"])
def test_removing_the_email_and_the_last_passkey_racing_leaves_one(
    env: Env, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    phone, spare = Authenticator(), Authenticator()
    session = verified_account(env)
    assert add_passkey(session, phone)["http"] == 200 and add_passkey(session, spare)["http"] == 200
    session = call("POST", "/me/devices/remove", {"id": spare.id}, session=session)["session"]  # an epoch now
    stale = wiring.get().accounts.get(account_id(session))
    assert stale is not None
    store, fired = wiring.get().email, []
    real_cred, real_mail = AccountStore.remove_credential, EmailStore.remove_email

    def cred_racing(self: AccountStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            real_mail(store, stale, "another-epoch")
        real_cred(self, *args)

    def mail_racing(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            real_cred(wiring.get().accounts, stale, phone.id, "another-epoch")
        real_mail(self, *args)

    if first == "email":
        monkeypatch.setattr(AccountStore, "remove_credential", cred_racing)
        lost = call("POST", "/me/devices/remove", {"id": phone.id}, session=session)
    else:
        monkeypatch.setattr(EmailStore, "remove_email", mail_racing)
        lost = call("POST", "/me/email/remove", {}, session=session)
    assert fired and lost["http"] == 409
    left = wiring.get().accounts.get(stale.id)
    assert left is not None and (left.email is not None or len(left.credentials) == 1)


def test_an_account_holds_at_most_twenty_passkeys(env: Env) -> None:
    owner = passkey_sign_up(Authenticator(), "Ana")["session"]
    for _ in range(19):
        assert add_passkey(owner, Authenticator())["http"] == 200
    full = call("POST", "/me/devices/options", session=owner)
    assert full["http"] == 409 and full["error"] == "TOO_MANY_PASSKEYS"
