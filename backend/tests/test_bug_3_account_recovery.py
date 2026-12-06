"""B-3: account recovery locks a thief out, and a stranger cannot lock the owner out.
Design: docs/design/account-recovery.md. Each test up to "round 3" failed on 521e4f4; each one in "round 3"
failed on da44618 (the review of round 2); each one in "round 4" failed on 2e2c344 (the review of round 3, whose
attacks are F1 to F3); each one in "round 5" but M1 failed on 74d486e (the review of round 4; M1 guards
`_remove_device` writing against the account read with its session); each one in "round 6" but S11 and the
clearing guard failed on da9f2e1 (the review of round 5); in "round 7", R3, R4, R5, R5b and the link whose email
leaves the account failed on 95b79cc (the review of round 6), the rest guard what the fix keeps. No session, however
new, changes how anyone gets in: every such step carries a proof."""

import copy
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
from trato.adapters.store import _item
from trato.adapters.webauthn import WebAuthnError, b64url_decode
from trato.handlers import accounts_routes, wiring

ANA = "ana@correo.com"
THIEF = "ladron@correo.com"
NEW_PW = "otra contraseña nueva"
MIN = 60 * 1000


def pw_proof(password: str = PW) -> dict[str, Any]:
    return {"password": password}


def passkey_proof(phone: Authenticator, **kw: Any) -> dict[str, Any]:
    """An assertion of `phone` over a sign-in challenge, sent as the proof of another request."""
    opts = call("POST", "/auth/login/options")
    return {
        "challengeId": opts["challengeId"],
        "credential": phone.get(opts["publicKey"]["challenge"], ORIGIN, RP, **kw),
    }


def with_proof(body: dict[str, Any], proof: dict[str, Any] | None) -> dict[str, Any]:
    return body if proof is None else {**body, "proof": proof}


def add_passkey(session: str, phone: Authenticator, proof: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = call("POST", "/me/devices/options", session=session)
    if opts["http"] != 200:
        return opts
    cred = phone.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = with_proof({"challengeId": opts["challengeId"], "credential": cred}, proof)
    return call("POST", "/me/devices/verify", body, session=session)


def remove_passkey(session: str, cred_id: str, proof: dict[str, Any] | None = None) -> dict[str, Any]:
    return call("POST", "/me/devices/remove", with_proof({"id": cred_id}, proof), session=session)


def confirm_link(email: str) -> dict[str, Any]:
    """Open the last confirmation link mailed to `email` (FakeMailer keeps its token as the mail's code)."""
    return call("POST", "/auth/email/confirm", {"token": mailer().last_code(email)})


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


def fresh_sign_in(phone: Authenticator) -> str:
    r = passkey_sign_in(phone)
    assert r["http"] == 200, r
    return str(r["session"])


def owner_with_email(phone: Authenticator) -> str:
    """A passkey-first account with ANA linked afterwards: `phone` is older than the email."""
    owner = passkey_sign_up(phone, "Ana")["session"]
    pending = call("POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(phone)}, session=owner)
    assert verify(ANA, pending["pendingId"])["http"] == 200
    return fresh_sign_in(phone)


def account_id(session: str) -> str:
    return str(call("GET", "/me", session=session)["account"]["id"])


def owner_can_get_in(phone: Authenticator | None = None) -> bool:
    """Any way back left to the owner: her passkey, her password, or a reset link to her inbox."""
    if phone is not None and passkey_sign_in(phone)["http"] == 200:
        return True
    if login(ANA, PW, ip="9.9.9.9")["http"] == 200:
        return True
    before = len(mailer().sent)
    call("POST", "/auth/password/forgot", {"email": ANA}, ip="9.9.9.9")
    links = [m for m in mailer().sent[before:] if m.to == ANA and m.code]
    return bool(links) and reset(ANA, links[-1].code, "otra clave muy larga 7")["http"] == 200


# ---- 1. a planted passkey ----
def test_a_session_alone_cannot_add_a_passkey_or_an_email(env: Env) -> None:
    stolen = passkey_sign_up(Authenticator())["session"]  # just issued: as fresh as a session gets
    refused = add_passkey(stolen, Authenticator())
    assert refused["http"] == 403 and refused["error"] == "PROOF_REQUIRED"
    mail = call("POST", "/me/email", {"email": THIEF, "password": PW}, session=stolen)
    assert mail["http"] == 403 and mail["error"] == "PROOF_REQUIRED"
    wrong = add_passkey(stolen, Authenticator(), pw_proof())  # a passkey-only account has no password
    assert wrong["http"] == 403 and wrong["error"] == "PROOF_INVALID"


def test_a_proof_is_a_passkey_of_this_account_and_works_once(env: Env) -> None:
    mine, other = Authenticator(), Authenticator()
    owner = passkey_sign_up(mine, "Ana")["session"]
    passkey_sign_up(other, "Eve")
    assert add_passkey(owner, Authenticator(), passkey_proof(other))["error"] == "PROOF_INVALID"
    proof = passkey_proof(mine)
    assert add_passkey(owner, Authenticator(), proof)["http"] == 200
    assert add_passkey(owner, Authenticator(), proof)["error"] == "PROOF_INVALID"  # its challenge works once


def test_a_proof_moves_the_sign_count_like_a_sign_in(env: Env) -> None:
    phone = Authenticator()
    owner = passkey_sign_up(phone, "Ana")["session"]
    assert add_passkey(owner, Authenticator(), passkey_proof(phone, count=7))["http"] == 200
    assert passkey_sign_in(phone, count=7)["http"] == 401  # a count already seen is a clone


def test_password_proofs_are_counted_per_session(env: Env) -> None:
    session = verified_account(env)
    other = login(ANA, PW, ip="2.2.2.2")["session"]
    answers = [add_passkey(session, Authenticator(), pw_proof(f"adivinanza {i} xx"))["http"] for i in range(5)]
    assert answers == [403] * 5
    assert add_passkey(session, Authenticator(), pw_proof())["http"] == 429
    assert add_passkey(other, Authenticator(), pw_proof())["http"] == 200  # her other session is untouched


def test_a_reset_removes_a_passkey_the_thief_planted(env: Env) -> None:
    verified_account(env)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]  # he knows the password
    thief_phone = Authenticator()
    assert add_passkey(thief, thief_phone, pw_proof())["http"] == 200
    done = owner_resets()
    assert passkey_sign_in(thief_phone)["http"] == 401
    assert done["account"]["credentials"] == []
    assert call("GET", "/me", session=thief)["http"] == 401


def test_devices_are_listed_and_the_owner_removes_the_planted_one(env: Env) -> None:
    mine, theirs = Authenticator(), Authenticator()
    owner = passkey_sign_up(mine)["session"]
    assert add_passkey(owner, theirs, passkey_proof(mine))["http"] == 200  # her phone was in his hands
    thief = passkey_sign_in(theirs)["session"]
    listed = call("GET", "/me/devices", session=owner)
    assert listed["http"] == 200 and [d["id"] for d in listed["devices"]] == [mine.id, theirs.id]
    bare = remove_passkey(owner, theirs.id)
    assert bare["http"] == 403 and bare["error"] == "PROOF_REQUIRED"
    gone = remove_passkey(owner, theirs.id, passkey_proof(mine))
    assert gone["http"] == 200 and [c["id"] for c in gone["account"]["credentials"]] == [mine.id]
    assert call("GET", "/me", session=thief)["http"] == 401  # every other device is signed out
    assert call("GET", "/me", session=gone["session"])["http"] == 200
    assert passkey_sign_in(theirs)["http"] == 401
    assert remove_passkey(gone["session"], theirs.id, passkey_proof(mine))["http"] == 404
    last = remove_passkey(gone["session"], mine.id, passkey_proof(mine))
    assert last["http"] == 409 and last["error"] == "LAST_ACCESS"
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
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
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
# 1. a thief's own mailbox cannot remove the owner's older passkeys
def test_a_reset_through_a_newer_mailbox_keeps_the_owners_older_passkeys(env: Env) -> None:
    owner_phone = Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    body = {"email": THIEF, "password": PW, "proof": passkey_proof(owner_phone)}
    pending = call("POST", "/me/email", body, session=owner)  # a mailbox she linked, later in his hands
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 200
    assert call("POST", "/auth/password/forgot", {"email": THIEF}, ip="6.6.6.6")["http"] == 202
    taken = reset(THIEF, mailer().last_code(THIEF), NEW_PW)
    assert taken["http"] == 200
    assert [c["id"] for c in taken["account"]["credentials"]] == [owner_phone.id]
    owner = fresh_sign_in(owner_phone)  # she still gets in
    me = call("GET", "/me", session=owner)["account"]
    assert me["email"] == "la***@correo.com" and isinstance(me["emailAt"], int)
    gone = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)
    assert gone["http"] == 200 and gone["account"]["email"] is None  # a passkey older than the email needs no link
    assert call("GET", "/me", session=taken["session"])["http"] == 401
    assert login(THIEF, NEW_PW, ip="6.6.6.6")["http"] == 401
    assert call("GET", "/me", session=gone["session"])["http"] == 200


def test_a_reset_still_removes_passkeys_added_after_the_email(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    pending = call(
        "POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(owner_phone)}, session=owner
    )
    assert verify(ANA, pending["pendingId"])["http"] == 200
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
    done = owner_resets()
    assert [c["id"] for c in done["account"]["credentials"]] == [owner_phone.id]
    assert passkey_sign_in(thief_phone)["http"] == 401 and passkey_sign_in(owner_phone)["http"] == 200


def test_the_email_is_removed_only_through_its_mailbox_and_never_as_the_last_way_in(env: Env) -> None:
    session = verified_account(env, "beto@correo.com")  # email first: every passkey it gets is newer
    last = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=session)
    assert last["http"] == 409 and last["error"] == "LAST_ACCESS"
    newer = Authenticator()
    assert add_passkey(session, newer, pw_proof())["http"] == 200
    still = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=session)  # it would leave with the email
    assert still["http"] == 409 and still["error"] == "LAST_ACCESS"
    phone = Authenticator()
    session = owner_with_email(phone)
    other = login(ANA, PW, ip="2.2.2.2")["session"]
    bare = call("POST", "/me/email/remove", {}, session=session)
    assert bare["http"] == 403 and bare["error"] == "PROOF_REQUIRED"
    asked = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=session)  # the password is no older
    assert asked["http"] == 202 and login(ANA, PW)["http"] == 200  # nothing changes until the mailbox confirms
    mail = mailer().sent[-1]
    assert mail.to == ANA and f"http://localhost:8787/#/correo/{mail.code}" in mail.body
    gone = confirm_link(ANA)
    assert gone["http"] == 200 and gone["removed"] is True
    assert call("GET", "/me", session=other)["http"] == 401
    assert login(ANA, PW)["http"] == 401
    assert confirm_link(ANA)["http"] == 400
    owner = fresh_sign_in(phone)
    assert call("GET", "/me", session=owner)["account"]["email"] is None
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(phone)}, session=owner)["http"] == 404


def test_the_email_is_replaced_through_both_mailboxes(env: Env) -> None:
    session = verified_account(env)
    old_session = login(ANA, PW, ip="2.2.2.2")["session"]
    assert forgot(ANA)["http"] == 202
    reset_link = mailer().last_code(ANA)
    new = "ana.nueva@correo.com"
    asked = call("POST", "/me/email/change", {"email": new, "password": NEW_PW, "proof": pw_proof()}, session=session)
    assert asked["http"] == 202 and mailer().sent[-1].to == ANA  # the link goes to the current address
    assert not [m for m in mailer().sent if m.to == new]
    token = mailer().last_code(ANA)
    started = confirm_link(ANA)
    assert started["http"] == 202 and started["email"] == new
    assert call("POST", "/auth/email/confirm", {"token": token})["http"] == 400  # one use
    assert login(new, NEW_PW)["http"] == 401  # not until the new inbox confirms
    done = verify(new, started["pendingId"])
    assert done["http"] == 200 and done["account"]["email"] == "an***@correo.com"
    assert call("GET", "/me", session=done["session"])["http"] == 200
    assert login(ANA, PW)["http"] == 401 and login(new, NEW_PW)["http"] == 200
    assert call("GET", "/me", session=old_session)["http"] == 401
    assert reset(ANA, reset_link, "otra clave muy larga 7")["http"] == 400  # a reset link to the old address dies


# 2. pending work of a signed-in account dies with its epoch
def test_a_pending_email_from_before_a_passkey_removal_cannot_be_verified(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    assert add_passkey(owner, thief_phone, passkey_proof(owner_phone))["http"] == 200
    stolen = fresh_sign_in(thief_phone)
    body = {"email": THIEF, "password": PW, "proof": passkey_proof(thief_phone)}
    pending = call("POST", "/me/email", body, session=stolen, ip="6.6.6.6")
    assert pending["http"] == 202
    gone = remove_passkey(fresh_sign_in(owner_phone), thief_phone.id, passkey_proof(owner_phone))
    assert gone["http"] == 200
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 400
    env.clock[0] += 60 * MIN
    call("POST", "/auth/email/resend", {"email": THIEF, "pendingId": pending["pendingId"]}, ip="6.6.6.7")
    assert verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))["http"] == 400
    assert call("GET", "/me", session=gone["session"])["account"]["email"] is None


def test_a_pending_email_change_from_before_a_reset_cannot_be_verified(env: Env) -> None:
    session = verified_account(env)
    new, pw = "ana.nueva@correo.com", "otra clave muy larga 7"
    asked = call("POST", "/me/email/change", {"email": new, "password": pw, "proof": pw_proof()}, session=session)
    assert asked["http"] == 202
    started = confirm_link(ANA)
    assert started["http"] == 202
    owner_resets()
    assert verify(new, started["pendingId"])["http"] == 400
    assert login(ANA, NEW_PW)["http"] == 200 and login(new, pw)["http"] == 401


def test_a_passkey_challenge_from_before_the_epoch_moved_is_refused(env: Env) -> None:
    mine, other = Authenticator(), Authenticator()
    owner = passkey_sign_up(mine, "Ana")["session"]
    assert add_passkey(owner, other, passkey_proof(mine))["http"] == 200
    opts = call("POST", "/me/devices/options", session=owner)
    gone = remove_passkey(owner, other.id, passkey_proof(mine))
    assert gone["http"] == 200
    cred = Authenticator().create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": passkey_proof(mine)}
    late = call("POST", "/me/devices/verify", body, session=gone["session"])
    assert late["http"] == 400 and late["error"] == "CHALLENGE_INVALID"


# 3. a passkey added while a reset runs does not survive it
def test_a_passkey_added_in_flight_during_a_reset_does_not_survive_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    verified_account(env)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    real, fired = AccountStore.add_credential, []

    def slow(self: AccountStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            owner_resets()  # after the thief's proof was checked, before his passkey is written
        real(self, *args)

    monkeypatch.setattr(AccountStore, "add_credential", slow)
    thief_phone = Authenticator()
    assert add_passkey(thief, thief_phone, pw_proof())["http"] in (401, 409)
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
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], phone, pw_proof())["http"] == 200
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
            fired.append(True)  # his passkey commits after the reset read the account
            assert add_passkey(session, thief_phone, pw_proof())["http"] == 200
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
    assert add_passkey(owner, second, passkey_proof(first))["http"] == 200
    assert add_passkey(owner, third, passkey_proof(first))["http"] == 200
    owner = remove_passkey(owner, third.id, passkey_proof(first))["session"]  # the account has an epoch
    stale = wiring.get().accounts.get(account_id(owner))
    assert stale is not None
    real, fired = AccountStore.remove_credential, []

    def racing(self: AccountStore, account: Any, cred_id: str, epoch: str) -> None:
        if not fired:
            fired.append(True)
            real(self, stale, second.id, "another-epoch")  # the other removal wins first
        real(self, account, cred_id, epoch)

    monkeypatch.setattr(AccountStore, "remove_credential", racing)
    lost = remove_passkey(owner, first.id, passkey_proof(first))
    assert lost["http"] == 409
    assert passkey_sign_in(first)["http"] == 200


@pytest.mark.parametrize("first", ["email", "passkey"])
def test_removing_the_email_and_the_last_passkey_racing_leaves_one(
    env: Env, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    phone, spare = Authenticator(), Authenticator()
    session = owner_with_email(phone)
    assert add_passkey(session, spare, pw_proof())["http"] == 200
    session = remove_passkey(session, spare.id, pw_proof())["session"]  # an epoch now
    stale = wiring.get().accounts.get(account_id(session))
    assert stale is not None
    store, fired = wiring.get().email, []
    real_cred, real_mail = AccountStore.remove_credential, EmailStore.remove_email

    def cred_racing(self: AccountStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            real_mail(store, stale, ANA, stale.epoch, "another-epoch")
        real_cred(self, *args)

    def mail_racing(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            real_cred(wiring.get().accounts, stale, phone.id, "another-epoch")
        real_mail(self, *args)

    if first == "email":
        monkeypatch.setattr(AccountStore, "remove_credential", cred_racing)
        lost = remove_passkey(session, phone.id, pw_proof())
        assert lost["http"] == 409
    else:
        asked = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=session)
        assert asked["http"] == 202
        monkeypatch.setattr(EmailStore, "remove_email", mail_racing)
        lost = confirm_link(ANA)
        assert lost["http"] == 400
    assert fired
    left = wiring.get().accounts.get(stale.id)
    assert left is not None and (left.email is not None or len(left.credentials) == 1)


def test_an_account_holds_at_most_twenty_passkeys(env: Env) -> None:
    phone = Authenticator()
    owner = passkey_sign_up(phone, "Ana")["session"]
    for _ in range(19):
        assert add_passkey(owner, Authenticator(), passkey_proof(phone))["http"] == 200
    full = call("POST", "/me/devices/options", session=owner)
    assert full["http"] == 409 and full["error"] == "TOO_MANY_PASSKEYS"


# ---- round 4: the review of round 3 ----
# F1. a session held for a moment changes nothing about access
def test_F1a_a_stolen_session_cannot_change_the_email(env: Env) -> None:
    stolen = verified_account(env)  # the owner's session; the thief does not know PW
    for proof in (None, pw_proof("clave del ladron 99")):
        body = with_proof({"email": THIEF, "password": "clave del ladron 99"}, proof)
        assert call("POST", "/me/email/change", body, session=stolen, ip="6.6.6.6")["http"] == 403
    assert not [m for m in mailer().sent if m.to == THIEF]
    assert owner_can_get_in()


def test_F1b_a_stolen_session_cannot_plant_a_passkey_or_drop_the_email(env: Env) -> None:
    stolen = verified_account(env)
    thief_phone = Authenticator()
    assert add_passkey(stolen, thief_phone)["http"] == 403
    assert call("POST", "/me/email/remove", {}, session=stolen, ip="6.6.6.6")["http"] in (403, 409)
    assert passkey_sign_in(thief_phone)["http"] == 401
    assert owner_can_get_in()


def test_F1c_a_stolen_passkey_session_cannot_move_the_email_or_her_passkey(env: Env) -> None:
    owner_phone = Authenticator()
    stolen = owner_with_email(owner_phone)  # held for a moment
    moved = call("POST", "/me/email/change", {"email": THIEF, "password": "clave del ladron 99"}, session=stolen)
    assert moved["http"] == 403
    assert remove_passkey(stolen, owner_phone.id)["http"] == 403
    assert call("POST", "/me/email/remove", {}, session=stolen)["http"] == 403
    assert passkey_sign_in(owner_phone)["http"] == 200 and owner_can_get_in()


def test_a_thief_with_the_password_cannot_move_or_drop_the_email_and_a_reset_evicts_him(env: Env) -> None:
    owner_with_email(Authenticator())  # an older passkey, so the email may go at all
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    body = {"email": THIEF, "password": "clave del ladron 99", "proof": pw_proof()}
    assert call("POST", "/me/email/change", body, session=thief, ip="6.6.6.6")["http"] == 202
    change_link = mailer().last_code(ANA)  # only the owner's mailbox can confirm
    thief_phone = Authenticator()
    assert add_passkey(thief, thief_phone, pw_proof())["http"] == 200
    dropped = call("POST", "/me/email/remove", {"proof": passkey_proof(thief_phone)}, session=thief, ip="6.6.6.6")
    assert dropped["http"] == 202  # his passkey is newer than the email: it needs the mailbox too
    remove_link = mailer().last_code(ANA)
    assert not [m for m in mailer().sent if m.to == THIEF]
    assert login(ANA, PW)["http"] == 200
    owner_resets()
    assert call("GET", "/me", session=thief)["http"] == 401 and passkey_sign_in(thief_phone)["http"] == 401
    for link in (change_link, remove_link):  # links from before the reset are dead
        late = call("POST", "/auth/email/confirm", {"token": link})
        assert late["http"] == 400 and late["error"] == "LINK_INVALID"
    assert login(ANA, NEW_PW)["http"] == 200


def test_only_a_passkey_older_than_the_email_skips_the_mailbox(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    pending = call(
        "POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(owner_phone)}, session=owner
    )
    assert verify(ANA, pending["pendingId"])["http"] == 200
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    assert add_passkey(thief, thief_phone, pw_proof())["http"] == 200
    body = {"email": THIEF, "password": "clave del ladron 99", "proof": passkey_proof(thief_phone)}
    assert call("POST", "/me/email/change", body, session=thief)["http"] == 202
    assert not [m for m in mailer().sent if m.to == THIEF] and mailer().sent[-1].to == ANA
    new = "ana.nueva@correo.com"
    owner = fresh_sign_in(owner_phone)
    body = {"email": new, "password": NEW_PW, "proof": passkey_proof(owner_phone)}
    mine = call("POST", "/me/email/change", body, session=owner)
    assert mine["http"] == 202 and mailer().sent[-1].to == new  # straight to the new address's code
    assert verify(new, mine["pendingId"])["http"] == 200


def test_an_email_link_lasts_an_hour(env: Env) -> None:
    session = owner_with_email(Authenticator())
    assert call("POST", "/me/email/remove", {"proof": pw_proof()}, session=session)["http"] == 202
    env.clock[0] += 61 * MIN
    assert confirm_link(ANA)["http"] == 400
    assert login(ANA, PW)["http"] == 200


# F2. a change of email cannot launder a planted passkey into an older one
def test_F2_a_change_of_email_inherits_which_passkeys_are_older(env: Env) -> None:
    verified_account(env)
    thief_phone = Authenticator()
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
    new = "ana.nueva@correo.com"
    s = login(ANA, PW)["session"]
    assert (
        call("POST", "/me/email/change", {"email": new, "password": NEW_PW, "proof": pw_proof()}, session=s)["http"]
        == 202
    )
    started = confirm_link(ANA)
    assert verify(new, started["pendingId"])["http"] == 200
    assert forgot(new)["http"] == 202
    assert reset(new, mailer().last_code(new), "otra clave muy larga 7")["http"] == 200
    assert passkey_sign_in(thief_phone)["http"] == 401, "the planted passkey survived the owner's reset"


# F3. a session is issued at the epoch its own write set, never at one read after it
def test_F3a_a_reset_session_dies_when_the_epoch_moves_right_after_the_reset(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_phone = Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    body = {"email": THIEF, "password": PW, "proof": passkey_proof(owner_phone)}
    assert verify(THIEF, call("POST", "/me/email", body, session=owner)["pendingId"])["http"] == 200
    call("POST", "/auth/password/forgot", {"email": THIEF}, ip="6.6.6.6")
    link = mailer().last_code(THIEF)
    real, fired = EmailStore.reset, []

    def reset_then_owner_acts(self: EmailStore, *a: Any, **k: Any) -> None:
        real(self, *a, **k)
        if not fired:  # between the thief's reset commit and its session write, the owner removes his email
            fired.append(None)
            owner = fresh_sign_in(owner_phone)
            fired[0] = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)

    monkeypatch.setattr(EmailStore, "reset", reset_then_owner_acts)
    thief = reset(THIEF, link, NEW_PW)
    assert fired and fired[0]["http"] == 200
    assert thief["http"] != 200 or call("GET", "/me", session=thief["session"])["http"] == 401


def test_F3b_a_verify_session_dies_when_the_epoch_moves_right_after_the_link(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_phone, spare = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    assert add_passkey(owner, spare, passkey_proof(owner_phone))["http"] == 200
    holder = fresh_sign_in(spare)
    body = {"email": THIEF, "password": PW, "proof": passkey_proof(spare)}
    pending = call("POST", "/me/email", body, session=holder, ip="6.6.6.6")
    real, fired = EmailStore.link, []

    def link_then_owner_acts(self: EmailStore, *a: Any, **k: Any) -> None:
        real(self, *a, **k)
        if not fired:
            fired.append(None)
            fired[0] = remove_passkey(fresh_sign_in(owner_phone), spare.id, passkey_proof(owner_phone))

    monkeypatch.setattr(EmailStore, "link", link_then_owner_acts)
    thief = verify(THIEF, pending["pendingId"], mailer().last_code(THIEF))
    assert fired and fired[0]["http"] == 200
    assert thief["http"] != 200 or call("GET", "/me", session=thief["session"])["http"] == 401


def test_F3c_a_removal_session_dies_when_the_epoch_moves_right_after_the_removal(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b, c = Authenticator(), Authenticator(), Authenticator()
    owner = passkey_sign_up(a, "Ana")["session"]
    assert add_passkey(owner, b, passkey_proof(a))["http"] == 200
    assert add_passkey(owner, c, passkey_proof(a))["http"] == 200
    real, fired = AccountStore.remove_credential, []

    def remove_then_another(self: AccountStore, *args: Any) -> None:
        real(self, *args)
        if not fired:
            fired.append(None)
            fired[0] = remove_passkey(fresh_sign_in(a), c.id, passkey_proof(a))

    monkeypatch.setattr(AccountStore, "remove_credential", remove_then_another)
    first = remove_passkey(fresh_sign_in(b), b.id, passkey_proof(b))
    assert fired and fired[0]["http"] == 200
    assert first["http"] != 200 or call("GET", "/me", session=first["session"])["http"] == 401


def test_F3d_an_email_removal_session_dies_when_the_epoch_moves_right_after_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_phone, spare = Authenticator(), Authenticator()
    owner = passkey_sign_up(owner_phone, "Ana")["session"]
    assert add_passkey(owner, spare, passkey_proof(owner_phone))["http"] == 200  # both older than the email
    body = {"email": ANA, "password": PW, "proof": passkey_proof(owner_phone)}
    assert verify(ANA, call("POST", "/me/email", body, session=owner)["pendingId"])["http"] == 200
    real, fired = EmailStore.remove_email, []

    def remove_then_another(self: EmailStore, *args: Any) -> None:
        real(self, *args)
        if not fired:
            fired.append(None)
            fired[0] = remove_passkey(fresh_sign_in(spare), spare.id, passkey_proof(spare))

    monkeypatch.setattr(EmailStore, "remove_email", remove_then_another)
    owner = fresh_sign_in(owner_phone)
    first = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)
    assert fired and fired[0]["http"] == 200
    assert first["http"] != 200 or call("GET", "/me", session=first["session"])["http"] == 401


# ---- round 5: the review of round 4 ----
# N1. removing the email removes the passkeys newer than it, so none can become "older" than the next email
def test_N1_dropping_the_email_with_an_older_passkey_removes_the_planted_one(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner_with_email(owner_phone)
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
    owner = fresh_sign_in(owner_phone)
    gone = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)
    assert gone["http"] == 200
    assert [c["id"] for c in gone["account"]["credentials"]] == [owner_phone.id]
    assert passkey_sign_in(thief_phone)["http"] == 401
    p = call(
        "POST",
        "/me/email",
        {"email": ANA, "password": PW, "proof": passkey_proof(owner_phone)},
        session=gone["session"],
    )
    assert verify(ANA, p["pendingId"])["http"] == 200
    owner_resets()
    assert passkey_sign_in(thief_phone)["http"] == 401 and passkey_sign_in(owner_phone)["http"] == 200


def test_N1b_after_the_owner_drops_the_email_the_planted_passkey_cannot_take_the_account(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner_with_email(owner_phone)
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
    owner = fresh_sign_in(owner_phone)
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)["http"] == 200
    thief = passkey_sign_in(thief_phone)
    assert thief["http"] == 401
    assert passkey_sign_in(owner_phone)["http"] == 200


def test_N1c_the_owner_drops_a_stolen_mailbox_and_keeps_her_account(env: Env) -> None:
    """The thief reads her mailbox: he resets, signs in and plants his passkey. She drops the email with her older
    passkey, without the mailbox. His passkey leaves with the email, so he cannot link his own and remove hers."""
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner_with_email(owner_phone)
    assert forgot(ANA)["http"] == 202
    stolen_pw = "clave del ladron 99"
    assert reset(ANA, mailer().last_code(ANA), stolen_pw)["http"] == 200
    thief = login(ANA, stolen_pw, ip="6.6.6.6")["session"]
    assert add_passkey(thief, thief_phone, pw_proof(stolen_pw))["http"] == 200
    owner = fresh_sign_in(owner_phone)
    gone = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)
    assert gone["http"] == 200
    assert passkey_sign_in(thief_phone)["http"] == 401
    assert login(ANA, stolen_pw, ip="6.6.6.6")["http"] == 401
    assert passkey_sign_in(owner_phone)["http"] == 200


def test_dropping_the_email_through_its_mailbox_also_removes_the_newer_passkeys(env: Env) -> None:
    owner_phone, thief_phone = Authenticator(), Authenticator()
    owner = owner_with_email(owner_phone)
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], thief_phone, pw_proof())["http"] == 200
    assert call("POST", "/me/email/remove", {"proof": pw_proof()}, session=owner)["http"] == 202
    assert confirm_link(ANA)["http"] == 200
    assert passkey_sign_in(thief_phone)["http"] == 401
    owner = fresh_sign_in(owner_phone)
    assert [d["id"] for d in call("GET", "/me/devices", session=owner)["devices"]] == [owner_phone.id]
    assert wiring.get().accounts.account_for_credential(thief_phone.id) is None  # its row went with it


def test_a_removal_link_confirmed_while_a_reset_lands_removes_nothing(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The reset keeps the passkey count (hers is older than the email) but moves the epoch: the link dies."""
    owner_phone = Authenticator()
    owner = owner_with_email(owner_phone)
    assert call("POST", "/me/email/remove", {"proof": pw_proof()}, session=owner)["http"] == 202
    link = mailer().last_code(ANA)
    real, fired = EmailStore.remove_email, []

    def reset_then_remove(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(owner_resets())
        real(self, *args)

    monkeypatch.setattr(EmailStore, "remove_email", reset_then_remove)
    late = call("POST", "/auth/email/confirm", {"token": link})
    assert fired and late["http"] == 400
    assert login(ANA, NEW_PW)["http"] == 200


def test_a_passkey_added_while_the_email_is_dropped_is_not_left_half_removed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A passkey that lands between the removal's read and its write: the removal loses, nothing is half done."""
    owner_phone, late = Authenticator(), Authenticator()
    owner_with_email(owner_phone)
    real, fired = EmailStore.remove_email, []

    def add_then_remove(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], late, pw_proof()))
        real(self, *args)

    monkeypatch.setattr(EmailStore, "remove_email", add_then_remove)
    owner = fresh_sign_in(owner_phone)
    lost = call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)
    assert fired and fired[0]["http"] == 200
    assert lost["http"] == 409
    left = wiring.get().accounts.get(account_id(owner))
    assert left is not None and left.email == ANA and {c.id for c in left.credentials} == {owner_phone.id, late.id}


# N5. strangers registering her address cannot block the owner's change of email
def test_N5_strangers_signing_up_the_address_do_not_block_the_owners_email_links(env: Env) -> None:
    phone = Authenticator()
    owner = owner_with_email(phone)
    for i in range(12):  # four IPs spend the inbox's sign-up mails for the hour
        register(ANA, "otra clave larga 1", ip=f"4.4.{i // 3}.1")
    assert register(ANA, "otra clave larga 1", ip="4.4.9.1")["http"] == 429
    body = {"email": "ana.nueva@correo.com", "password": NEW_PW, "proof": pw_proof()}
    assert call("POST", "/me/email/change", body, session=owner, ip="9.9.9.9")["http"] == 202
    assert call("POST", "/me/email/remove", {"proof": pw_proof()}, session=owner, ip="9.9.9.8")["http"] == 202
    assert [m.to for m in mailer().sent[-2:]] == [ANA, ANA]


def test_email_links_are_capped_per_account_and_per_ip(env: Env) -> None:
    owner_with_email(Authenticator())

    def ask(ip: str) -> int:  # a session of its own each time: password proofs count per session
        return int(
            call("POST", "/me/email/remove", {"proof": pw_proof()}, session=login(ANA, PW)["session"], ip=ip)["http"]
        )

    assert [ask(f"5.5.5.{i}") for i in range(10)] == [202] * 10
    assert ask("7.7.7.7") == 429  # ten links to one account an hour, from any IP
    env.clock[0] += 61 * MIN
    for i in range(10):
        register(f"otra{i}@correo.com", "otra clave larga 1", ip="8.8.8.8")
    assert ask("8.8.8.8") == 429  # the caller's IP is still counted first


# M1. a passkey removal writes against the account its session was checked with
def test_M1_a_passkey_removal_racing_a_reset_issues_no_session_after_it(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner_phone, spare = Authenticator(), Authenticator()
    owner = owner_with_email(owner_phone)
    assert add_passkey(owner, spare, passkey_proof(owner_phone))["http"] == 200
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    real, fired = accounts_routes._proof, []

    def proof_then_reset(*a: Any) -> Any:
        r = real(*a)
        if not fired:
            fired.append(owner_resets())
        return r

    monkeypatch.setattr(accounts_routes, "_proof", proof_then_reset)
    got = remove_passkey(thief, owner_phone.id, pw_proof())
    assert fired
    assert got["http"] != 200 or call("GET", "/me", session=got["session"])["http"] == 401
    assert passkey_sign_in(owner_phone)["http"] == 200


# guards the review's own reverts found untested
def test_a_passkey_challenge_for_adding_a_device_is_not_a_proof(env: Env) -> None:
    phone = Authenticator()
    owner = passkey_sign_up(phone, "Ana")["session"]
    opts = call("POST", "/me/devices/options", session=owner)
    proof = {"challengeId": opts["challengeId"], "credential": phone.get(opts["publicKey"]["challenge"], ORIGIN, RP)}
    refused = call("POST", "/me/email", {"email": THIEF, "password": PW, "proof": proof}, session=owner)
    assert refused["http"] == 403 and refused["error"] == "PROOF_INVALID"


def test_a_password_proof_is_checked_against_this_accounts_own_email(env: Env) -> None:
    verified_account(env, THIEF)  # the thief's own account, password PW
    stolen = passkey_sign_up(Authenticator(), "Ana")["session"]  # hers has no email, so no password
    proof = {"password": PW, "email": THIEF}
    refused = add_passkey(stolen, Authenticator(), proof)
    assert refused["http"] == 403 and refused["error"] == "PROOF_INVALID"


def test_dropping_the_email_never_deletes_an_email_row_of_another_account(env: Env) -> None:
    owner_phone = Authenticator()
    owner = owner_with_email(owner_phone)
    store = wiring.get().email
    store.db.update_item(  # a row out of step with its account: the removal must not touch it
        TableName=store.table,
        Key=_item({"pk": f"EMAIL#{ANA}", "sk": "META"}),
        UpdateExpression="SET accountId = :b",
        ExpressionAttributeValues=_item({":b": "another-account"}),
    )
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(owner_phone)}, session=owner)["http"] == 409
    row = store.get(ANA)
    assert row is not None and row.account_id == "another-account"


# ---- round 6: the review of round 5 ----
def _plant_on_k1s_id(k1: Authenticator) -> tuple[Authenticator, dict[str, Any]]:
    """The thief knows the password, not the mailbox. He removes the owner's older passkey with a password proof and
    registers his own key under its credential id: an authenticator picks its own id."""
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    assert remove_passkey(thief, k1.id, pw_proof())["http"] == 200
    planted = Authenticator()
    planted.credential_id = b64url_decode(k1.id)
    return planted, add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], planted, pw_proof())


def _keeps(session_or_id: str) -> tuple[str, ...]:
    account = wiring.get().accounts.get(session_or_id)
    assert account is not None
    return account.email_keeps


def _seed_keeps(aid: str, ids: list[str]) -> None:
    """An account row as round 5 left it: `emailKeeps` may still list passkeys that were removed."""
    store = wiring.get().accounts
    store.db.update_item(
        TableName=store.table,
        Key=_item({"pk": f"ACCOUNT#{aid}", "sk": "META"}),
        UpdateExpression="SET emailKeeps = list_append(emailKeeps, :x)",
        ExpressionAttributeValues=_item({":x": ids}),
    )


# S2, S3. an id in `emailKeeps` names a key that still exists; a removed one's id cannot come back
def test_S2_a_key_planted_under_a_removed_older_passkeys_id_does_not_survive_her_reset(env: Env) -> None:
    k1 = Authenticator()
    owner_with_email(k1)
    planted, _ = _plant_on_k1s_id(k1)
    owner_resets()
    assert passkey_sign_in(planted)["http"] == 401


def test_S3_a_key_planted_under_a_removed_older_passkeys_id_cannot_drop_her_email(env: Env) -> None:
    k1 = Authenticator()
    aid = account_id(owner_with_email(k1))
    planted, _ = _plant_on_k1s_id(k1)
    thief = passkey_sign_in(planted)
    if thief["http"] == 200:
        call("POST", "/me/email/remove", {"proof": passkey_proof(planted)}, session=thief["session"])
    account = wiring.get().accounts.get(aid)
    assert account is not None and account.email == ANA


def test_S3b_after_that_attempt_the_owner_still_gets_back_in(env: Env) -> None:
    k1 = Authenticator()
    owner_with_email(k1)
    planted, _ = _plant_on_k1s_id(k1)
    thief = passkey_sign_in(planted)
    if thief["http"] == 200:
        call("POST", "/me/email/remove", {"proof": passkey_proof(planted)}, session=thief["session"])
    assert owner_can_get_in(k1)


def test_removing_a_passkey_also_removes_its_id_from_the_keys_older_than_the_email(env: Env) -> None:
    k1, k2 = Authenticator(), Authenticator()
    s = owner_with_email(k1)
    assert add_passkey(s, k2, passkey_proof(k1))["http"] == 200
    aid = account_id(s)
    assert _keeps(aid) == (k1.id,)
    assert remove_passkey(fresh_sign_in(k2), k1.id, passkey_proof(k2))["http"] == 200
    assert _keeps(aid) == ()


def test_an_id_still_listed_as_older_than_the_email_cannot_be_registered_again(env: Env) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    aid, gone = account_id(s), Authenticator()
    _seed_keeps(aid, [gone.id])  # a removed passkey round 5 left in the list
    refused = add_passkey(s, gone, passkey_proof(k1))
    assert refused["http"] == 409 and refused["error"] == "CREDENTIAL_EXISTS"
    assert [c.id for c in (wiring.get().accounts.get(aid) or pytest.fail()).credentials] == [k1.id]


# S1. dropping the email with a passkey keeps the sign count its proof just wrote
def test_S1_dropping_the_email_with_a_passkey_keeps_the_count_its_proof_wrote(env: Env) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    clone = copy.deepcopy(k1)  # a copy of the key taken now, at the same counter
    gone = call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)
    assert gone["http"] == 200, gone
    assert passkey_sign_in(clone)["http"] == 401  # replays the count the owner just used
    assert passkey_sign_in(k1)["http"] == 200


def test_dropping_the_email_clears_which_passkeys_were_older(env: Env) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    gone = call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)
    assert gone["http"] == 200
    assert _keeps(account_id(gone["session"])) == ()


# S8. her reset gives the owner back her link budget
def test_S8_a_password_holder_spending_the_link_budget_does_not_outlast_her_reset(env: Env) -> None:
    owner_with_email(Authenticator())
    for i in range(10):
        thief = login(ANA, PW, ip=f"6.6.{i}.6")["session"]
        call("POST", "/me/email/remove", {"proof": pw_proof()}, session=thief, ip=f"6.6.{i}.6")
    owner_resets()
    s = login(ANA, NEW_PW, ip="9.9.9.9")["session"]
    body = {"email": "nuevo@correo.com", "password": NEW_PW, "proof": pw_proof(NEW_PW)}
    assert call("POST", "/me/email/change", body, session=s, ip="9.9.9.9")["http"] == 202


# S11. LAST_ACCESS reads the passkeys the account holds, not only the ids listed as older
def test_S11_with_the_older_passkey_gone_the_email_stays(env: Env) -> None:
    k1, k2 = Authenticator(), Authenticator()
    s = owner_with_email(k1)
    assert add_passkey(s, k2, passkey_proof(k1))["http"] == 200
    gone = remove_passkey(fresh_sign_in(k2), k1.id, passkey_proof(k2))
    assert gone["http"] == 200
    r = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=gone["session"])
    if r["http"] == 202:
        confirm_link(ANA)
    assert passkey_sign_in(k2)["http"] == 200 or login(ANA, PW)["http"] == 200, "no way in left"
    assert r["http"] == 409 and r["error"] == "LAST_ACCESS"


def test_S11b_an_older_id_listed_for_a_removed_passkey_does_not_let_the_email_go(env: Env) -> None:
    k1, k2 = Authenticator(), Authenticator()
    s = owner_with_email(k1)
    assert add_passkey(s, k2, passkey_proof(k1))["http"] == 200
    s = fresh_sign_in(k2)
    aid = account_id(s)
    assert remove_passkey(s, k1.id, passkey_proof(k2))["http"] == 200
    _seed_keeps(aid, [k1.id])  # as round 5 left it
    s = fresh_sign_in(k2)
    r = call("POST", "/me/email/remove", {"proof": pw_proof()}, session=s)
    assert r["http"] == 409 and r["error"] == "LAST_ACCESS"
    assert "Cambiar correo" in r["detail"]


# each condition of these writes checks what the request read; the rows are put out of step between read and write
def _set_on_account(aid: str, expression: str, values: dict[str, Any]) -> None:
    store = wiring.get().accounts
    store.db.update_item(
        TableName=store.table,
        Key=_item({"pk": f"ACCOUNT#{aid}", "sk": "META"}),
        UpdateExpression=expression,
        ExpressionAttributeValues=_item(values),
    )


def test_dropping_the_email_refuses_when_the_accounts_email_is_not_the_one_read(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    aid, real = account_id(s), EmailStore.remove_email

    def move_then_remove(self: EmailStore, *args: Any) -> None:
        _set_on_account(aid, "SET email = :e", {":e": "otra@correo.com"})
        real(self, *args)

    monkeypatch.setattr(EmailStore, "remove_email", move_then_remove)
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)["http"] == 409
    assert (wiring.get().accounts.get(aid) or pytest.fail()).email == "otra@correo.com"


def test_dropping_the_email_removes_each_passkey_only_where_it_was_read(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    k1, k2 = Authenticator(), Authenticator()
    s = owner_with_email(k1)
    assert add_passkey(s, k2, passkey_proof(k1))["http"] == 200
    aid, real = account_id(s), EmailStore.remove_email

    def swap_then_remove(self: EmailStore, *args: Any) -> None:
        now = wiring.get().accounts.get(aid) or pytest.fail()
        swapped = [{"id": c.id, "alg": c.alg, "publicKey": c.public_key, "signCount": c.sign_count,
                    "createdAt": c.created_at} for c in reversed(now.credentials)]  # fmt: skip
        _set_on_account(aid, "SET credentials = :c", {":c": swapped})
        real(self, *args)

    monkeypatch.setattr(EmailStore, "remove_email", swap_then_remove)
    s = fresh_sign_in(k1)
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)["http"] == 409
    assert {c.id for c in (wiring.get().accounts.get(aid) or pytest.fail()).credentials} == {k1.id, k2.id}


def test_removing_a_passkey_takes_its_own_id_out_of_the_older_ones(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    k1, k2 = Authenticator(), Authenticator()
    owner = passkey_sign_up(k1, "Ana")["session"]
    assert add_passkey(owner, k2, passkey_proof(k1))["http"] == 200
    owner = fresh_sign_in(k1)
    p = call("POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(k1)}, session=owner)
    assert verify(ANA, p["pendingId"])["http"] == 200
    aid, real = account_id(owner), AccountStore.remove_credential
    assert set(_keeps(aid)) == {k1.id, k2.id}

    def reorder_then_remove(self: AccountStore, *args: Any) -> None:
        _set_on_account(aid, "SET emailKeeps = :k", {":k": list(reversed(_keeps(aid)))})
        real(self, *args)

    monkeypatch.setattr(AccountStore, "remove_credential", reorder_then_remove)
    remove_passkey(fresh_sign_in(k2), k1.id, passkey_proof(k2))
    left = wiring.get().accounts.get(aid) or pytest.fail()
    assert set(left.email_keeps) <= {c.id for c in left.credentials} and k2.id in left.email_keeps


def test_a_passkey_removal_racing_the_first_email_leaves_no_removed_id_listed(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    k1, k2 = Authenticator(), Authenticator()
    owner = passkey_sign_up(k1, "Ana")["session"]
    assert add_passkey(owner, k2, passkey_proof(k1))["http"] == 200
    owner = fresh_sign_in(k1)
    p = call("POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(k1)}, session=owner)
    aid, real, fired = account_id(owner), AccountStore.remove_credential, []

    def link_then_remove(self: AccountStore, *args: Any) -> None:
        if not fired:
            fired.append(verify(ANA, p["pendingId"]))  # the first email lands; it does not move the epoch
        real(self, *args)

    monkeypatch.setattr(AccountStore, "remove_credential", link_then_remove)
    got = remove_passkey(owner, k1.id, passkey_proof(k1))
    assert fired and fired[0]["http"] == 200
    left = wiring.get().accounts.get(aid) or pytest.fail()
    assert set(left.email_keeps) <= {c.id for c in left.credentials}, got


# ---- round 7: the review of round 6. A reset link is bound to the mailbox, not to the session epoch ----
def _thief_rotates_epoch(ip: str = "6.6.6.6") -> None:
    """Password only: add a throwaway passkey, then remove it. Each rotates the account's session epoch."""
    s = login(ANA, PW, ip=ip)["session"]
    junk = Authenticator()
    assert add_passkey(s, junk, pw_proof())["http"] == 200
    assert remove_passkey(s, junk.id, pw_proof())["http"] == 200


def _reset_links_to_ana() -> list[str]:
    return [m.code for m in mailer().sent if m.to == ANA and m.code and "contraseña" in m.subject.lower()]


# R4. a password holder rotating the epoch does not kill the link in her inbox
def test_R4_a_password_thief_rotating_the_epoch_does_not_kill_her_reset_link(env: Env) -> None:
    verified_account(env)  # email-first: no passkey of hers is older than the email
    assert call("POST", "/auth/password/forgot", {"email": ANA}, ip="9.9.9.9")["http"] == 202
    token = mailer().last_code(ANA)
    _thief_rotates_epoch()
    assert passkey_sign_in(Authenticator())["http"] == 401  # a sign-in of anyone moves nothing either
    done = reset(ANA, token, NEW_PW)
    assert done["http"] == 200, done
    assert login(ANA, PW, ip="6.6.6.6")["http"] == 401


# R5. with the inbox's reset mails spent, every link she holds still works after his rotations
def test_R5_a_password_thief_cannot_strand_her_with_the_reset_mails_spent(env: Env) -> None:
    verified_account(env)
    for ip in ("6.6.6.1", "6.6.6.2", "6.6.6.3", "6.6.6.4"):  # the inbox's 10 reset mails, 3 per IP
        for _ in range(3):
            call("POST", "/auth/password/forgot", {"email": ANA}, ip=ip)
    inbox = _reset_links_to_ana()
    assert len(inbox) == 10
    _thief_rotates_epoch()
    _thief_rotates_epoch("6.6.6.5")
    assert reset(ANA, inbox[3], NEW_PW)["http"] == 200
    assert login(ANA, PW, ip="6.6.6.9")["http"] == 401
    assert reset(ANA, inbox[7], "una tercera contraseña")["http"] == 400  # a reset still makes each link work once


# R5b. and with the account's change and removal links spent too
def test_R5b_a_password_thief_spending_every_budget_still_cannot_strand_her(env: Env) -> None:
    verified_account(env)
    for i in range(4):
        for _ in range(3):
            call("POST", "/auth/password/forgot", {"email": ANA}, ip=f"6.6.6.{i + 1}")
    for i in range(5):  # the account's 10 change links, 2 per session (5 password proofs each), own IPs
        s = login(ANA, PW, ip=f"6.6.7.{i}")["session"]
        for _ in range(2):
            body = {"email": f"x{i}@ladron.com", "password": "clave del ladron 99", "proof": pw_proof()}
            call("POST", "/me/email/change", body, session=s, ip=f"6.6.7.{i}")
    inbox = _reset_links_to_ana()
    _thief_rotates_epoch()
    before = len(mailer().sent)
    assert call("POST", "/auth/password/forgot", {"email": ANA}, ip="9.9.9.9")["http"] == 202
    assert len(mailer().sent) == before  # the inbox already holds its ten links
    assert reset(ANA, inbox[0], NEW_PW)["http"] == 200
    assert login(ANA, PW, ip="6.6.6.9")["http"] == 401


# R3. a reset removes only the dropped passkeys; it never writes back a sign count it read
def test_R3_a_reset_keeps_a_sign_count_written_after_its_read(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    aid, real, fired = account_id(s), EmailStore.reset, []

    def sign_in_then_reset(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(passkey_sign_in(k1)["http"])
        real(self, *args)

    monkeypatch.setattr(EmailStore, "reset", sign_in_then_reset)
    owner_resets()
    assert fired == [200]
    stored = (wiring.get().accounts.get(aid) or pytest.fail()).credentials
    assert [c.id for c in stored] == [k1.id] and stored[0].sign_count == k1.sign_count


def test_a_reset_removes_each_passkey_only_where_it_was_read(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    k1, t = Authenticator(), Authenticator()
    s = owner_with_email(k1)
    assert add_passkey(login(ANA, PW, ip="6.6.6.6")["session"], t, pw_proof())["http"] == 200
    aid, real, fired = account_id(s), EmailStore.reset, []

    def swap_then_reset(self: EmailStore, *args: Any) -> None:
        if not fired:
            fired.append(True)
            now = wiring.get().accounts.get(aid) or pytest.fail()
            swapped = [{"id": c.id, "alg": c.alg, "publicKey": c.public_key, "signCount": c.sign_count,
                        "createdAt": c.created_at} for c in reversed(now.credentials)]  # fmt: skip
            _set_on_account(aid, "SET credentials = :c", {":c": swapped})
        real(self, *args)

    monkeypatch.setattr(EmailStore, "reset", swap_then_reset)
    owner_resets()
    assert fired and [c.id for c in (wiring.get().accounts.get(aid) or pytest.fail()).credentials] == [k1.id]
    assert passkey_sign_in(t)["http"] == 401 and passkey_sign_in(k1)["http"] == 200


# the mailbox moves: a link to an address the account no longer holds, or held before, is dead
def test_a_reset_link_dies_when_its_email_leaves_the_account(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_with_email(Authenticator())
    assert forgot(ANA)["http"] == 202
    token, real = mailer().last_code(ANA), EmailStore.reset
    aid = (wiring.get().email.get(ANA) or pytest.fail()).account_id

    def move_then_reset(self: EmailStore, *args: Any) -> None:
        _set_on_account(aid, "SET email = :e", {":e": "otra@correo.com"})
        real(self, *args)

    monkeypatch.setattr(EmailStore, "reset", move_then_reset)
    assert reset(ANA, token, NEW_PW)["http"] == 400
    assert login(ANA, PW)["http"] == 200


def test_a_reset_link_dies_when_the_email_is_dropped_and_linked_again(env: Env) -> None:
    k1 = Authenticator()
    s = owner_with_email(k1)
    assert forgot(ANA)["http"] == 202
    token = mailer().last_code(ANA)
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)["http"] == 200
    s = fresh_sign_in(k1)
    p = call("POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(k1)}, session=s)
    assert verify(ANA, p["pendingId"])["http"] == 200
    assert reset(ANA, token, NEW_PW)["http"] == 400
    assert login(ANA, PW)["http"] == 200


def test_a_reset_link_dies_when_the_email_is_changed_and_changed_back(env: Env) -> None:
    k1, other = Authenticator(), "ana.nueva@correo.com"
    owner_with_email(k1)
    assert forgot(ANA)["http"] == 202
    token = mailer().last_code(ANA)
    for to in (other, ANA):  # her older passkey skips the mailbox; the new one confirms with its code
        s = fresh_sign_in(k1)
        body = {"email": to, "password": PW, "proof": passkey_proof(k1)}
        started = call("POST", "/me/email/change", body, session=s)
        assert started["http"] == 202, started
        assert verify(to, started["pendingId"])["http"] == 200
    assert reset(ANA, token, NEW_PW)["http"] == 400
    assert login(ANA, PW)["http"] == 200


# R6. dropping the email takes every planted passkey, not only the last one
def test_R6_dropping_the_email_removes_every_planted_passkey(env: Env) -> None:
    k1, t1, t2 = Authenticator(), Authenticator(), Authenticator()
    owner_with_email(k1)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    assert add_passkey(thief, t1, pw_proof())["http"] == 200
    assert add_passkey(thief, t2, pw_proof())["http"] == 200
    s = fresh_sign_in(k1)
    assert call("POST", "/me/email/remove", {"proof": passkey_proof(k1)}, session=s)["http"] == 200
    left = [c["id"] for c in call("GET", "/me/devices", session=fresh_sign_in(k1))["devices"]]
    assert left == [k1.id]
    assert passkey_sign_in(t1)["http"] == 401 and passkey_sign_in(t2)["http"] == 401


# the link budget comes back only with a reset that took effect
def test_a_dead_reset_link_does_not_clear_the_link_budget(env: Env) -> None:
    verified_account(env)
    assert forgot(ANA)["http"] == 202 and forgot(ANA)["http"] == 202
    first, second = _reset_links_to_ana()[-2:]
    assert reset(ANA, first, NEW_PW)["http"] == 200
    for i in range(5):  # she spends the account's 10 links herself, 2 per session
        s = login(ANA, NEW_PW, ip=f"9.9.{i}.9")["session"]
        for _ in range(2):
            body = {"email": "nuevo@correo.com", "password": NEW_PW, "proof": pw_proof(NEW_PW)}
            assert call("POST", "/me/email/change", body, session=s, ip=f"9.9.{i}.9")["http"] == 202
    assert reset(ANA, second, "una tercera contraseña")["http"] == 400
    s = login(ANA, NEW_PW, ip="9.9.8.9")["session"]
    body = {"email": "nuevo@correo.com", "password": NEW_PW, "proof": pw_proof(NEW_PW)}
    assert call("POST", "/me/email/change", body, session=s, ip="9.9.8.9")["http"] == 429


def test_a_reset_removes_every_planted_passkey(env: Env) -> None:
    k1, t1, t2 = Authenticator(), Authenticator(), Authenticator()
    owner_with_email(k1)
    thief = login(ANA, PW, ip="6.6.6.6")["session"]
    assert add_passkey(thief, t1, pw_proof())["http"] == 200
    assert add_passkey(thief, t2, pw_proof())["http"] == 200
    done = owner_resets()
    assert [c["id"] for c in done["account"]["credentials"]] == [k1.id]
    assert passkey_sign_in(t1)["http"] == 401 and passkey_sign_in(t2)["http"] == 401
    assert passkey_sign_in(k1)["http"] == 200


# --- round 7 review: a key swapped in during her reset; the recovery generation is fresh, not derived ---


def r7_forgot_link(ip: str = "9.9.9.9") -> str:
    before = len(mailer().sent)
    assert call("POST", "/auth/password/forgot", {"email": ANA}, ip=ip)["http"] == 202
    new = [m for m in mailer().sent[before:] if m.to == ANA and m.code]
    assert new, "no link reached her inbox"
    return new[-1].code


def r7_change_with_older(k: Authenticator, new: str) -> None:
    s = fresh_sign_in(k)
    p = call("POST", "/me/email/change", {"email": new, "password": NEW_PW, "proof": passkey_proof(k)}, session=s)
    assert p["http"] == 202 and "pendingId" in p, p
    assert verify(new, p["pendingId"])["http"] == 200


def test_A5_a_key_swapped_in_during_her_reset_does_not_survive_it(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A password thief, between her reset's read and its write, removes her older key and adds his own: same count."""
    k1 = Authenticator()
    owner_with_email(k1)
    link = r7_forgot_link()
    real, fired = EmailStore.reset, []
    y = Authenticator()

    def race(self: EmailStore, *a: Any) -> None:
        if not fired:
            fired.append(1)
            s = login(ANA, PW, ip="6.6.6.6")["session"]
            fired.append(remove_passkey(s, k1.id, pw_proof())["http"])
            s = login(ANA, PW, ip="6.6.6.6")["session"]
            fired.append(add_passkey(s, y, pw_proof())["http"])
        real(self, *a)

    monkeypatch.setattr(EmailStore, "reset", race)
    r = reset(ANA, link, NEW_PW)
    monkeypatch.setattr(EmailStore, "reset", real)
    assert fired[1:] == [200, 200]
    assert not (r["http"] == 200 and passkey_sign_in(y)["http"] == 200), "a thief passkey survived a successful reset"


def test_A2b_a_second_email_round_trip_also_kills_the_link(env: Env) -> None:
    """X->Y->X, link sent at X, X->Y->X again: the link stays dead (the generation is fresh, not derived)."""
    k1 = Authenticator()
    owner_with_email(k1)
    r7_change_with_older(k1, "ana2@correo.com")
    r7_change_with_older(k1, ANA)
    old = r7_forgot_link()
    r7_change_with_older(k1, "ana2@correo.com")
    r7_change_with_older(k1, ANA)
    assert reset(ANA, old, "otra clave distinta 7")["http"] == 400


def test_a_newer_key_swapped_in_during_a_reset_leaves_no_lookup_row(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A password thief swaps one newer key for another between the reset's read and its write: the reset retries,
    removes the swapped-in key too, and leaves no CRED# row pointing at the account."""
    k1, k2, y = Authenticator(), Authenticator(), Authenticator()
    owner_with_email(k1)
    s = login(ANA, PW, ip="7.7.7.7")["session"]
    assert add_passkey(s, k2, pw_proof())["http"] == 200
    link = r7_forgot_link()
    real, fired = EmailStore.reset, []

    def race(self: EmailStore, *a: Any) -> None:
        if not fired:
            fired.append(1)
            t = login(ANA, PW, ip="6.6.6.6")["session"]
            fired.append(remove_passkey(t, k2.id, pw_proof())["http"])
            t = login(ANA, PW, ip="6.6.6.6")["session"]
            fired.append(add_passkey(t, y, pw_proof())["http"])
        real(self, *a)

    monkeypatch.setattr(EmailStore, "reset", race)
    assert reset(ANA, link, NEW_PW)["http"] == 200
    assert fired[1:] == [200, 200]
    assert passkey_sign_in(y)["http"] == 401
    db = wiring.get().store.db
    assert "Item" not in db.get_item(TableName="t", Key=_item({"pk": f"CRED#{y.id}", "sk": "META"}))
