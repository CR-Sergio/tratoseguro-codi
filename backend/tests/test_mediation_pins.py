"""Only a passkey pinned at deploy time can rule. A password, a mailbox or a passkey added later proves nothing
here, and a thief who fails to rule spends none of the owner's hourly budget."""

from typing import Any

import pytest
import test_mediation
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up
from test_email_accounts import PW, call, forgot, mailer, passkey_proof, verify
from test_mediation import (
    NOTE,
    OPEN,
    Case,
    Person,
    World,
    authorize,
    bearer,
    email_person,
    passkey_person,
    proof,
)

from trato.domain.model import Disputed, FundedInPerson
from trato.handlers import wiring
from trato.handlers.wiring import default_policy
from trato.service import Applied, apply

world = test_mediation.world
THIEF_IP = "6.6.6.6"
MED_EMAIL = "mediadora@correo.com"


def mint_passkey(session: str, password: str) -> Authenticator:
    """What a thief does with a session and a password: enrol their own passkey, proved by the password."""
    opts = call("POST", "/me/devices/options", {}, session=session, ip=THIEF_IP)
    key = Authenticator()
    cred = key.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": {"password": password}}
    assert call("POST", "/me/devices/verify", body, session=session, ip=THIEF_IP)["http"] == 200
    return key


def thief_rules(case: Case, session: str, key: Authenticator) -> dict[str, Any]:
    body = {"outcome": "REFUND", "note": NOTE, "proof": proof(key)}
    return call("POST", f"/mediation/disputes/{case.id}/rule", body, session=session, ip=THIEF_IP)


def parties(env: Env) -> tuple[Person, Person]:
    return passkey_person(env, "Vendedora")[1], passkey_person(env, "Comprador")[1]


def refused(r: dict[str, Any], case: Case) -> None:
    assert r["http"] == 403 and r["error"] == "PASSKEY_REQUIRED", r
    assert isinstance(case.state(), Disputed)


def test_a_phished_password_cannot_mint_a_passkey_that_rules(env: Env) -> None:
    seller, buyer = parties(env)
    authorize(email_person(env, "Mediadora", MED_EMAIL))
    case = Case(env, seller, buyer)
    login = call("POST", "/auth/email/login", {"email": MED_EMAIL, "password": PW}, ip=THIEF_IP)
    refused(thief_rules(case, login["session"], mint_passkey(login["session"], PW)), case)


def test_a_passkey_first_mediator_whose_email_and_password_are_phished(env: Env) -> None:
    seller, buyer = parties(env)
    phone = Authenticator()
    made = sign_up(env, phone, "Mediadora Passkey")
    authorize(Person(made["session"], made["account"]["id"], "Mediadora Passkey"))
    added = call("POST", "/me/email", {"email": MED_EMAIL, "password": PW, "proof": passkey_proof(phone)},
                 session=made["session"])  # fmt: skip
    assert verify(MED_EMAIL, added["pendingId"])["http"] == 200
    case = Case(env, seller, buyer)
    login = call("POST", "/auth/email/login", {"email": MED_EMAIL, "password": PW}, ip=THIEF_IP)
    refused(thief_rules(case, login["session"], mint_passkey(login["session"], PW)), case)


def test_a_mailbox_alone_cannot_mint_a_passkey_that_rules(env: Env) -> None:
    seller, buyer = parties(env)
    authorize(email_person(env, "Mediadora", MED_EMAIL))
    case = Case(env, seller, buyer)
    assert forgot(MED_EMAIL)["http"] == 202
    new_pw = "la contraseña del ladrón"
    reset = call(
        "POST", "/auth/password/reset", {"token": mailer().last_code(MED_EMAIL), "password": new_pw}, ip=THIEF_IP
    )
    refused(thief_rules(case, reset["session"], mint_passkey(reset["session"], new_pw)), case)


def test_the_owner_of_a_pinned_passkey_still_rules(env: Env) -> None:
    seller, buyer = parties(env)
    phone = Authenticator()
    made = sign_up(env, phone, "Mediadora Passkey")
    owner = Person(made["session"], made["account"]["id"], "Mediadora Passkey")
    authorize(owner)
    case = Case(env, seller, buyer)
    r = case.rule(owner, {"outcome": "REFUND", "note": NOTE, "proof": proof(phone)})
    assert r["http"] == 200


def test_a_passkey_of_the_owner_added_after_the_deploy_does_not_rule(world: World) -> None:
    case = world.case()
    opts = call("POST", "/me/devices/options", {}, session=world.mediator.session)
    later = Authenticator()
    body = {"challengeId": opts["challengeId"], "credential": later.create(opts["publicKey"]["challenge"], ORIGIN, RP),
            "proof": passkey_proof(world.phone)}  # fmt: skip
    assert call("POST", "/me/devices/verify", body, session=world.mediator.session)["http"] == 200
    refused(case.rule(world.mediator, {"outcome": "REFUND", "note": NOTE, "proof": proof(later)}), case)
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 200


def test_each_pinned_passkey_of_an_account_rules(world: World) -> None:
    second = Authenticator()
    opts = call("POST", "/me/devices/options", {}, session=world.mediator.session)
    body = {"challengeId": opts["challengeId"], "credential": second.create(opts["publicKey"]["challenge"], ORIGIN, RP),
            "proof": passkey_proof(world.phone)}  # fmt: skip
    assert call("POST", "/me/devices/verify", body, session=world.mediator.session)["http"] == 200
    authorize(world.mediator)  # the deploy pins both
    assert len(wiring.get().mediators[world.mediator.id]) == 2
    case = world.case()
    assert case.rule(world.mediator, {"outcome": "REFUND", "note": NOTE, "proof": proof(second)})["http"] == 200


def test_a_thief_without_the_pinned_passkey_burns_none_of_the_twenty(world: World) -> None:
    case = world.case()
    stranger = Authenticator()
    junk = [
        {"outcome": "REFUND", "note": NOTE},
        {"outcome": "REFUND", "note": NOTE, "proof": {"password": "x"}},
        {"outcome": "REFUND", "note": NOTE, "proof": proof(world.phone, tamper=True)},
        {"outcome": "REFUND", "note": NOTE, "proof": proof(stranger)},
    ]
    for i in range(80):
        assert case.rule(world.mediator, junk[i % 4])["http"] == 403
    thief = mint_passkey_with_proof(world)
    for _ in range(25):
        assert case.rule(world.mediator, {"outcome": "REFUND", "note": NOTE, "proof": proof(thief)})["http"] == 403
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 200
    for _ in range(19):
        assert case.rule(world.mediator, world.ruling("REFUND"))["error"] == "NOT_ACCEPTED_IN_STATE"
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 429


def mint_passkey_with_proof(world: World) -> Authenticator:
    opts = call("POST", "/me/devices/options", {}, session=world.mediator.session)
    key = Authenticator()
    body = {"challengeId": opts["challengeId"], "credential": key.create(opts["publicKey"]["challenge"], ORIGIN, RP),
            "proof": passkey_proof(world.phone)}  # fmt: skip
    assert call("POST", "/me/devices/verify", body, session=world.mediator.session)["http"] == 200
    return key


def test_a_deal_made_while_the_list_had_mediators_cannot_be_disputed_after_it_empties(world: World) -> None:
    case = world.case(opening=False)
    deps = wiring.get()
    deps.mediators = {}  # a deploy removed every mediator; the deal still carries its dispute rules
    assert case.state().__class__ is FundedInPerson and deps.policy.disputes is not None
    body = {"statement": "Entregué el teléfono", "photos": []}
    r = bearer("POST", f"/deals/{case.id}/dispute", case.seller_token, body)
    assert r["http"] == 409 and r["error"] == "DISPUTES_OFF"
    assert isinstance(case.state(), FundedInPerson)
    deps.mediators = {world.mediator.id: frozenset({"x" * 22})}  # a later deploy brings one back
    assert bearer("POST", f"/deals/{case.id}/dispute", case.seller_token, body)["http"] == 200


def test_the_policy_rule_also_holds_when_the_list_is_empty(world: World) -> None:
    deps = wiring.get()
    deps.policy = default_policy(disputes=False)
    case = world.case(opening=False)
    r = apply(world.env.store, case.id, OPEN, "SELLER", world.env.clock[0])
    assert not isinstance(r, Applied)


def test_me_reads_no_events_and_my_deals_reads_one_set_per_deal(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.case()
    world.case(title="Otro")
    store, calls = wiring.get().store, []
    real = store.events
    monkeypatch.setattr(store, "events", lambda deal_id: (calls.append(deal_id), real(deal_id))[1])
    assert call("GET", "/me", session=world.seller.session)["http"] == 200
    assert calls == []
    listed = call("GET", "/me/deals", session=world.seller.session)
    assert len(calls) == 2 and all(d["disputed"] is True for d in listed["deals"])
