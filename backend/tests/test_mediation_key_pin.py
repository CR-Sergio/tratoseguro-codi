"""Round 3 of F-30: the pin is the key, not the id. The authenticator picks a credential id, so a thief who removes
the mediator's pinned passkey and registers his own key under the same id must still get a 403, and the deal must
stay Disputed. Each pin set below also holds the credential ids, the shape round 2 pinned: nothing but a key
fingerprint may count."""

from typing import Any

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up
from test_email_accounts import PW, call, forgot, mailer, passkey_proof, verified_account, verify
from test_mediation import NOTE, Case, Person, fingerprint, passkey_person, proof

from trato.adapters.webauthn import b64url_decode
from trato.domain.model import Closed, Disputed
from trato.handlers import wiring

MED_EMAIL = "mediadora@correo.com"
THIEF_IP = "6.6.6.6"
THIEF_PW = "la contraseña del ladrón"


def pin(*people: Person) -> None:
    """The deploy's pin for each account: the fingerprints of its keys now, and (as a decoy) their credential ids."""
    deps = wiring.get()
    pinned: dict[str, frozenset[str]] = {}
    for p in people:
        found = deps.accounts.get(p.id)
        assert found is not None
        pinned[p.id] = frozenset(
            {*(fingerprint(c.public_key) for c in found.credentials), *(c.id for c in found.credentials)}
        )
    deps.mediators = pinned


def parties(env: Env) -> tuple[Person, Person]:
    return passkey_person(env, "Vendedora")[1], passkey_person(env, "Comprador")[1]


def passkey_first_mediator_with_email(env: Env) -> tuple[Authenticator, Person]:
    phone = Authenticator()
    made = sign_up(env, phone, "Mediadora")
    owner = Person(made["session"], made["account"]["id"], "Mediadora")
    body = {"email": MED_EMAIL, "password": PW, "proof": passkey_proof(phone)}
    added = call("POST", "/me/email", body, session=owner.session)
    assert verify(MED_EMAIL, added["pendingId"])["http"] == 200
    pin(owner)
    return phone, owner


def email_first_mediator_with_passkey(env: Env) -> tuple[Authenticator, Person]:
    session = verified_account(env, MED_EMAIL, PW)
    owner_id = call("GET", "/me", session=session)["account"]["id"]
    opts = call("POST", "/me/devices/options", {}, session=session)
    phone = Authenticator()
    cred = phone.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": {"password": PW}}
    assert call("POST", "/me/devices/verify", body, session=session)["http"] == 200
    owner = Person(session, owner_id, "Mediadora")
    pin(owner)
    return phone, owner


def remove_with_password(session: str, cred_id: str, password: str) -> str:
    body = {"id": cred_id, "proof": {"password": password}}
    r = call("POST", "/me/devices/remove", body, session=session, ip=THIEF_IP)
    assert r["http"] == 200, r
    return str(r["session"])


def register_under_id(session: str, cred_id: str, password: str) -> Authenticator:
    """The thief's own key, with the credential id the client chose: the owner's."""
    opts = call("POST", "/me/devices/options", {}, session=session, ip=THIEF_IP)
    assert opts["http"] == 200, opts
    key = Authenticator()
    key.credential_id = b64url_decode(cred_id)
    cred = key.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": {"password": password}}
    assert call("POST", "/me/devices/verify", body, session=session, ip=THIEF_IP)["http"] == 200
    return key


def rule(case: Case, session: str, key: Authenticator, outcome: str = "RELEASE") -> dict[str, Any]:
    body = {"outcome": outcome, "note": NOTE, "proof": proof(key)}
    return call("POST", f"/mediation/disputes/{case.id}/rule", body, session=session, ip=THIEF_IP)


def refused(r: dict[str, Any], case: Case) -> None:
    case.env.drain(case.id)
    assert r["http"] == 403 and r.get("error") == "PASSKEY_REQUIRED", r
    assert isinstance(case.state(), Disputed)


def test_b1a_a_password_alone_cannot_swap_the_key_under_the_pinned_id(env: Env) -> None:
    seller, buyer = parties(env)
    phone, _ = passkey_first_mediator_with_email(env)
    case = Case(env, seller, buyer)
    login = call("POST", "/auth/email/login", {"email": MED_EMAIL, "password": PW}, ip=THIEF_IP)
    session = remove_with_password(login["session"], phone.id, PW)
    key = register_under_id(session, phone.id, PW)
    refused(rule(case, session, key), case)


def test_b1b_a_mailbox_alone_cannot_swap_the_key_under_an_older_pinned_id(env: Env) -> None:
    seller, buyer = parties(env)
    phone, _ = passkey_first_mediator_with_email(env)
    case = Case(env, seller, buyer)
    assert forgot(MED_EMAIL)["http"] == 202
    code = mailer().last_code(MED_EMAIL)
    reset = call("POST", "/auth/password/reset", {"token": code, "password": THIEF_PW}, ip=THIEF_IP)
    session = remove_with_password(reset["session"], phone.id, THIEF_PW)
    key = register_under_id(session, phone.id, THIEF_PW)
    refused(rule(case, session, key, "REFUND"), case)


def test_b1c_a_mailbox_alone_cannot_swap_the_key_under_a_newer_pinned_id(env: Env) -> None:
    seller, buyer = parties(env)
    phone, _ = email_first_mediator_with_passkey(env)
    case = Case(env, seller, buyer)
    assert forgot(MED_EMAIL)["http"] == 202
    code = mailer().last_code(MED_EMAIL)
    reset = call("POST", "/auth/password/reset", {"token": code, "password": THIEF_PW}, ip=THIEF_IP)
    key = register_under_id(reset["session"], phone.id, THIEF_PW)
    refused(rule(case, reset["session"], key, "REFUND"), case)


def test_a_passkey_pinned_for_account_a_presented_by_account_b_gets_passkey_required(env: Env) -> None:
    seller, buyer = parties(env)
    _, a = passkey_person(env, "Mediadora A")
    phone_b, b = passkey_person(env, "Mediador B")
    other_b = Authenticator()  # B's second passkey: the one pinned for B
    opts = call("POST", "/me/devices/options", {}, session=b.session)
    cred = other_b.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": passkey_proof(phone_b)}
    assert call("POST", "/me/devices/verify", body, session=b.session)["http"] == 200
    # a pairing mistake on the deploy: B's first key is pinned for A, and B's second key for B
    found = wiring.get().accounts.get(b.id)
    assert found is not None
    key_b, second_b = (c.public_key for c in found.credentials)
    wiring.get().mediators = {a.id: frozenset({fingerprint(key_b)}), b.id: frozenset({fingerprint(second_b)})}
    case = Case(env, seller, buyer)
    refused(rule(case, b.session, phone_b), case)  # B rules with a key pinned for A
    r = rule(case, a.session, phone_b)  # A's session with B's key: not A's key at all
    assert r["http"] == 403 and r["error"] in ("PASSKEY_REQUIRED", "PROOF_INVALID")
    assert isinstance(case.state(), Disputed)


def test_the_owners_own_pinned_passkey_still_rules(env: Env) -> None:
    seller, buyer = parties(env)
    phone, owner = passkey_first_mediator_with_email(env)
    case = Case(env, seller, buyer)
    r = rule(case, owner.session, phone, "REFUND")
    assert r["http"] == 200, r
    env.drain(case.id)
    assert isinstance(case.state(), Closed)


def test_me_lists_the_fingerprint_of_each_passkey_to_pin(env: Env) -> None:
    phone, owner = passkey_person(env, "Mediadora")
    second = Authenticator()
    opts = call("POST", "/me/devices/options", {}, session=owner.session)
    cred = second.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": passkey_proof(phone)}
    assert call("POST", "/me/devices/verify", body, session=owner.session)["http"] == 200
    found = wiring.get().accounts.get(owner.id)
    assert found is not None and len(found.credentials) == 2
    first, other = found.credentials
    assert fingerprint(first.public_key) != fingerprint(other.public_key)
    wiring.get().mediators = {owner.id: frozenset({fingerprint(other.public_key)})}
    listed = call("GET", "/me", session=owner.session)["account"]["credentials"]
    assert [(c["id"], c["fingerprint"], c["pinned"]) for c in listed] == [
        (first.id, fingerprint(first.public_key), False),
        (other.id, fingerprint(other.public_key), True),
    ]
    assert all(len(c["fingerprint"]) == 43 for c in listed) and phone.id in {c["id"] for c in listed}
