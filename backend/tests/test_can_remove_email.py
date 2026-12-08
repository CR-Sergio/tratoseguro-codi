"""F-25: /me says whether the email can go, and the remove route refuses exactly when it says no."""

from typing import Any

from authenticator import Authenticator
from conftest import Env
from test_bug_3_account_recovery import add_passkey, call, owner_with_email, passkey_proof, passkey_sign_up, pw_proof
from test_email_accounts import verified_account


def can_remove(session: str) -> Any:
    return call("GET", "/me", session=session)["account"]["canRemoveEmail"]


def remove_answer(session: str, proof: dict[str, Any]) -> dict[str, Any]:
    return call("POST", "/me/email/remove", {"proof": proof}, session=session)


def test_a_passkey_older_than_the_email_lets_it_go(env: Env) -> None:
    phone = Authenticator()
    session = owner_with_email(phone)
    assert can_remove(session) is True
    assert remove_answer(session, pw_proof())["http"] == 202


def test_an_account_born_with_email_cannot_remove_it(env: Env) -> None:
    session = verified_account(env, "beto@correo.com")
    assert can_remove(session) is False
    refused = remove_answer(session, pw_proof())
    assert refused["http"] == 409 and refused["error"] == "LAST_ACCESS"


def test_passkeys_that_came_after_the_email_do_not_count(env: Env) -> None:
    session = verified_account(env, "beto@correo.com")
    assert add_passkey(session, Authenticator(), pw_proof())["http"] == 200
    assert can_remove(session) is False
    refused = remove_answer(session, pw_proof())
    assert refused["http"] == 409 and refused["error"] == "LAST_ACCESS"


def test_an_account_without_email_cannot_remove_one(env: Env) -> None:
    phone = Authenticator()
    owner_with_email(phone)
    other = Authenticator()
    session = passkey_sign_up(other, "Luz")["session"]
    assert can_remove(session) is False
    assert remove_answer(session, passkey_proof(other))["http"] == 404
