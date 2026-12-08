"""The mediator routes on moto: who may read a case and rule on it, and what a mediator never sees.
A ruling moves held money, so each guard here has a test that fails when the guard is removed."""

import base64
import hashlib
import json
from dataclasses import dataclass, replace
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, sign_up
from test_demo_cap import _load_from_environment
from test_email_accounts import ANA, PW, call, verified_account

from trato.config import parse_mediators
from trato.domain.model import AddEvidence, Closed, Disputed, FundedInPerson, OpenDispute, Rejected, Settling
from trato.domain.settle import pass_hash
from trato.handlers import accounts_routes, api, wiring
from trato.handlers.accounts_routes import Proven
from trato.handlers.wiring import default_policy
from trato.service import Applied, apply

HOUR = 3_600_000
OPEN = OpenDispute("Entregué el teléfono en el café", ("a" * 64,))
ANSWER = AddEvidence("Nunca me lo dieron", ("b" * 64,))
NOTE = "El comprador no mostró el pase."


@dataclass
class Person:
    session: str
    id: str
    name: str


def passkey_person(env: Env, name: str) -> tuple[Authenticator, Person]:
    phone = Authenticator()
    made = sign_up(env, phone, name)
    assert made["http"] == 200, made
    return phone, Person(made["session"], made["account"]["id"], name)


def email_person(env: Env, name: str, email: str) -> Person:
    session = verified_account(env, email, PW)
    return Person(session, call("GET", "/me", session=session)["account"]["id"], name)


def proof(phone: Authenticator, **kw: Any) -> dict[str, Any]:
    opts = call("POST", "/auth/login/options")
    cred = phone.get(opts["publicKey"]["challenge"], ORIGIN, RP, **kw)
    return {"challengeId": opts["challengeId"], "credential": cred}


def fingerprint(public_key: str) -> str:
    """The pin, computed here on its own: base64url of the SHA-256 of the stored public key's bytes."""
    raw = base64.urlsafe_b64decode(public_key + "=" * (-len(public_key) % 4))
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def authorize(*people: Person) -> None:
    """What `-c mediators=` pins on a deploy: each account with the fingerprints of the keys it has now."""
    deps = wiring.get()
    pinned: dict[str, frozenset[str]] = {}
    for p in people:
        found = deps.accounts.get(p.id)
        assert found is not None
        pinned[p.id] = frozenset(fingerprint(c.public_key) for c in found.credentials)
    deps.mediators = pinned


def bearer(method: str, path: str, token: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "requestContext": {"http": {"method": method}},
        "rawPath": path,
        "headers": {"authorization": f"Bearer {token}"},
        "body": json.dumps(body or {}),
    }
    r = api.handler(event)
    return {**json.loads(r["body"]), "http": r["statusCode"]}


class Case:
    """One funded in-person deal between two signed-in accounts, with a dispute open."""

    def __init__(
        self,
        env: Env,
        seller: Person,
        buyer: Person,
        answered: bool = True,
        title: str = "Teléfono",
        opening: bool = True,
    ) -> None:
        self.env, self.seller, self.buyer = env, seller, buyer
        made = call("POST", "/deals", {"title": title, "amount": "50.00"}, session=seller.session)
        assert made["http"] == 201 and made["linked"] is True
        self.id, self.seller_token = made["dealId"], made["sellerToken"]
        joined = call("POST", f"/deals/{self.id}/join", {"invite": made["invite"]}, session=buyer.session)
        assert joined["http"] == 201 and joined["linked"] is True
        self.buyer_token = joined["buyerToken"]
        terms = call("GET", f"/deals/{self.id}")["termsHash"]
        for token in (self.seller_token, self.buyer_token):
            assert bearer("POST", f"/deals/{self.id}/sign", token, {"termsHash": terms})["http"] == 200
        env.drain(self.id)
        self.qr = bearer("GET", f"/deals/{self.id}", self.buyer_token)["charge"]["qrId"]
        assert env.webhook(*env.pey.pay(self.qr, env.now_s()))["http"] == 200
        env.drain(self.id)
        env.clock[0] += HOUR
        if not opening:
            return
        opened = apply(env.store, self.id, OPEN, "SELLER", env.clock[0])
        assert isinstance(opened, Applied) and isinstance(opened.deal.state, Disputed)
        if answered:
            assert isinstance(apply(env.store, self.id, ANSWER, "BUYER", env.clock[0]), Applied)
        env.drain(self.id)

    def state(self) -> object:
        loaded = self.env.store.load(self.id)
        assert loaded is not None
        return loaded[0].state

    def rule(self, mediator: Person, body: dict[str, Any]) -> dict[str, Any]:
        return call("POST", f"/mediation/disputes/{self.id}/rule", body, session=mediator.session)

    def read(self, mediator: Person) -> dict[str, Any]:
        return call("GET", f"/mediation/disputes/{self.id}", session=mediator.session)


@dataclass
class World:
    env: Env
    seller: Person
    buyer: Person
    phone: Authenticator
    mediator: Person

    def case(self, **kw: Any) -> Case:
        return Case(self.env, self.seller, self.buyer, **kw)

    def ruling(self, outcome: str = "RELEASE", **kw: Any) -> dict[str, Any]:
        return {"outcome": outcome, "note": NOTE, "proof": proof(self.phone), **kw}


@pytest.fixture
def world(env: Env) -> World:
    seller = passkey_person(env, "Vendedora Zorzal")[1]
    buyer = email_person(env, "Ana", ANA)
    phone, mediator = passkey_person(env, "Mediadora Colibrí")
    authorize(mediator)
    return World(env, seller, buyer, phone, mediator)


def test_a_ruling_through_the_route_settles_the_deal(world: World) -> None:
    case = world.case()
    r = case.rule(world.mediator, world.ruling("RELEASE"))
    assert r["http"] == 200 and r["state"] == "Settling"
    assert r["settlement"]["ruling"] == {"outcome": "RELEASE", "note": NOTE, "at": world.env.clock[0]}
    world.env.drain(case.id)
    closed = case.state()
    assert isinstance(closed, Closed) and closed.settlement.reason == "DISPUTE_RULING"
    assert closed.settlement.ruling is not None and closed.settlement.ruling.mediator == world.mediator.id
    assert str(closed.settlement.to_seller) != "0" and closed.settlement.to_buyer.centavos == 0


def test_a_refund_needs_no_answer_and_a_release_does(world: World) -> None:
    waiting = world.case(answered=False)
    early = waiting.rule(world.mediator, world.ruling("RELEASE"))
    assert early["http"] == 409 and early["error"] == "AWAITING_ANSWER"
    assert isinstance(waiting.state(), Disputed)
    assert waiting.rule(world.mediator, world.ruling("REFUND"))["http"] == 200
    assert isinstance(waiting.state(), Settling)


def test_a_ruling_at_the_deadline_is_refused(world: World) -> None:
    case = world.case()
    state = case.state()
    assert isinstance(state, Disputed)
    world.env.clock[0] = state.decide_by
    r = case.rule(world.mediator, world.ruling("REFUND"))
    assert r["http"] == 409 and r["error"] == "DISPUTE_OVER" and isinstance(case.state(), Disputed)


def test_a_second_ruling_is_refused_by_the_state(world: World) -> None:
    case = world.case()
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 200
    again = case.rule(world.mediator, world.ruling("RELEASE"))
    assert again["http"] == 409 and again["error"] == "NOT_ACCEPTED_IN_STATE"


ROUTES = [
    ("GET", "/mediation/disputes"),
    ("GET", "/mediation/disputes/{id}"),
    ("POST", "/mediation/disputes/{id}/rule"),
]


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_no_session_or_an_unknown_session_is_a_401(world: World, method: str, path: str) -> None:
    case = world.case()
    path = path.format(id=case.id)
    assert call(method, path)["http"] == 401
    assert call(method, path, session="not-a-session")["http"] == 401
    assert isinstance(case.state(), Disputed)


@pytest.mark.parametrize(("method", "path"), ROUTES)
def test_an_account_off_the_list_is_a_403_not_mediator(world: World, method: str, path: str) -> None:
    case = world.case()
    path = path.format(id=case.id)
    body = {"outcome": "REFUND", "note": NOTE, "proof": proof(world.phone)}
    for outsider in (world.seller, world.buyer):
        r = call(method, path, body, session=outsider.session)
        assert r["http"] == 403 and r["error"] == "NOT_MEDIATOR"
    authorize()
    gone = call(method, path, body, session=world.mediator.session)  # dropped by a deploy: the session is not enough
    assert gone["http"] == 403 and gone["error"] == "NOT_MEDIATOR" and isinstance(case.state(), Disputed)


@pytest.mark.parametrize("role", ["seller", "buyer"])
def test_a_mediator_linked_to_the_deal_cannot_rule_on_it(env: Env, role: str) -> None:
    phone, mediator = passkey_person(env, "Mediadora Colibrí")
    other = passkey_person(env, "Otra Persona")[1]
    authorize(mediator)
    case = Case(env, mediator, other) if role == "seller" else Case(env, other, mediator)
    r = case.rule(mediator, {"outcome": "REFUND", "note": NOTE, "proof": proof(phone)})
    assert r["http"] == 403 and r["error"] == "OWN_DEAL" and isinstance(case.state(), Disputed)
    assert case.read(mediator)["http"] == 200


def test_a_ruling_without_a_proof_is_refused(world: World) -> None:
    case = world.case()
    for body in ({"outcome": "REFUND", "note": NOTE}, {"outcome": "REFUND", "note": NOTE, "proof": "yes"}):
        r = case.rule(world.mediator, body)
        assert r["http"] == 403 and r["error"] == "PROOF_REQUIRED"
    assert isinstance(case.state(), Disputed)


def test_a_proof_that_does_not_verify_is_refused(world: World) -> None:
    case = world.case()
    bad = proof(world.phone, tamper=True)
    r = case.rule(world.mediator, {"outcome": "REFUND", "note": NOTE, "proof": bad})
    assert r["http"] == 403 and r["error"] == "PROOF_INVALID" and isinstance(case.state(), Disputed)


def test_a_password_proof_cannot_rule_even_when_it_is_right(env: Env) -> None:
    seller = passkey_person(env, "Vendedora Zorzal")[1]
    buyer = passkey_person(env, "Beto")[1]
    emailed = email_person(env, "Mediador Pass", "med@correo.com")
    authorize(emailed)
    case = Case(env, seller, buyer)
    for password in (PW, "otra contraseña"):  # a wrong one must not tell a phisher it was wrong
        r = case.rule(emailed, {"outcome": "REFUND", "note": NOTE, "proof": {"password": password}})
        assert r["http"] == 403 and r["error"] == "PASSKEY_REQUIRED"
    assert isinstance(case.state(), Disputed)


def test_a_proof_that_names_no_passkey_cannot_rule(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(accounts_routes, "_proof", lambda _a, _t, _b: Proven(None))
    case = world.case()
    r = case.rule(world.mediator, {"outcome": "REFUND", "note": NOTE, "proof": {"credential": {}}})
    assert r["http"] == 403 and r["error"] == "PASSKEY_REQUIRED" and isinstance(case.state(), Disputed)


def test_a_passkey_proof_works_once(world: World) -> None:
    case = world.case()
    body = world.ruling("REFUND")
    assert case.rule(world.mediator, body)["http"] == 200
    replay = world.case().rule(world.mediator, body)
    assert replay["http"] == 403 and replay["error"] == "PROOF_INVALID"


def test_at_most_twenty_rulings_an_hour_per_mediator(world: World) -> None:
    case = world.case()
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 200
    for _ in range(19):  # refused by the state, but every attempt with a proof counts
        assert case.rule(world.mediator, world.ruling("REFUND"))["error"] == "NOT_ACCEPTED_IN_STATE"
    limited = case.rule(world.mediator, world.ruling("REFUND"))
    assert limited["http"] == 429 and limited["error"] == "RATE_LIMITED"
    world.env.clock[0] += HOUR
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 409


def test_the_limit_is_per_mediator(world: World) -> None:
    phone2, second = passkey_person(world.env, "Mediador Dos")
    authorize(world.mediator, second)
    case = world.case()
    for _ in range(21):
        case.rule(world.mediator, world.ruling("REFUND"))
    assert case.rule(world.mediator, world.ruling("REFUND"))["http"] == 429
    assert case.rule(second, {"outcome": "REFUND", "note": NOTE, "proof": proof(phone2)})["http"] == 409


@pytest.mark.parametrize(
    ("patch", "error"),
    [
        ({"outcome": "SPLIT"}, "RULING_INVALID"),
        ({"outcome": None}, "RULING_INVALID"),
        ({"note": ""}, "NOTE_INVALID"),
        ({"note": "   "}, "NOTE_INVALID"),
        ({"note": "x" * 1001}, "NOTE_INVALID"),
        ({"note": 7}, "NOTE_INVALID"),
    ],
)
def test_the_outcome_and_the_note_are_checked_at_the_boundary(world: World, patch: dict[str, Any], error: str) -> None:
    case = world.case()
    r = case.rule(world.mediator, {**world.ruling("REFUND"), **patch})
    assert r["http"] == 400 and r["error"] == error and isinstance(case.state(), Disputed)


def test_a_note_of_a_thousand_characters_is_kept_whole(world: World) -> None:
    case = world.case()
    assert case.rule(world.mediator, world.ruling("REFUND", note="x" * 1000))["http"] == 200
    state = case.state()
    assert isinstance(state, Settling) and state.settlement.ruling is not None
    assert state.settlement.ruling.note == "x" * 1000


def test_a_mediator_reads_no_deal_without_a_dispute(world: World) -> None:
    made = call("POST", "/deals", {"title": "Bici", "amount": "50.00"}, session=world.seller.session)
    path = f"/mediation/disputes/{made['dealId']}"
    assert call("GET", path, session=world.mediator.session)["http"] == 404
    r = call("POST", f"{path}/rule", world.ruling("REFUND"), session=world.mediator.session)
    assert r["http"] == 404 and r["error"] == "DISPUTE_NOT_FOUND"
    for bad in ("0" * 32, "../me", "x"):
        assert call("GET", f"/mediation/disputes/{bad}", session=world.mediator.session)["http"] == 404
    assert call("GET", "/mediation/other", session=world.mediator.session)["http"] == 404


def test_the_list_puts_open_cases_by_deadline_then_resolved_newest_first(world: World) -> None:
    cases = []
    for n in range(4):  # funded one hour apart, so each decideBy is later than the one before
        cases.append(world.case(title=f"Caso {n}", answered=(n != 3)))
        world.env.clock[0] += HOUR
    for dropped in cases[:2]:
        assert dropped.rule(world.mediator, world.ruling("REFUND"))["http"] == 200
    listed = call("GET", "/mediation/disputes", session=world.mediator.session)
    assert listed["http"] == 200
    order = [d["dealId"] for d in listed["disputes"]]
    assert order == [cases[2].id, cases[3].id, cases[1].id, cases[0].id]
    two, three, one, zero = listed["disputes"]
    assert set(two) == {"dealId", "title", "amount", "state", "openedAt", "answerBy", "decideBy", "answered", "ready"}
    assert (two["title"], two["amount"], two["state"]) == ("Caso 2", "50.00", "Disputed")
    assert two["answered"] is True and two["ready"] is True
    assert three["answered"] is False and three["ready"] is False
    assert one["state"] == "Settling" and one["ready"] is False and zero["openedAt"] < one["openedAt"]
    assert three["decideBy"] > two["decideBy"] and three["answerBy"] > three["openedAt"]


def test_a_case_becomes_ready_when_the_buyer_runs_out_of_time(world: World) -> None:
    case = world.case(answered=False)
    state = case.state()
    assert isinstance(state, Disputed)
    ready = lambda: call("GET", "/mediation/disputes", session=world.mediator.session)["disputes"][0]["ready"]  # noqa: E731
    assert ready() is False
    world.env.clock[0] = state.answer_by
    assert ready() is True
    world.env.clock[0] = state.decide_by
    assert ready() is False


def test_the_case_view_has_what_the_design_lists(world: World) -> None:
    case = world.case()
    view = case.read(world.mediator)
    assert view["http"] == 200
    assert (view["title"], view["amount"], view["state"]) == ("Teléfono", "50.00", "Disputed")
    assert len(view["termsHash"]) == 64
    assert [(e["by"], e["statement"]) for e in view["entries"]] == [
        ("SELLER", OPEN.statement),
        ("BUYER", ANSWER.statement),
    ]
    assert [p["sha256"] for p in view["entries"][0]["photos"]] == ["a" * 64]
    assert view["entries"][0]["photos"][0]["url"] and view["entries"][1]["at"] > 0
    events = {(e["event"], e["by"]) for e in view["events"]}
    assert {("Signed", "SELLER"), ("DisputeOpened", "SELLER"), ("EvidenceAdded", "BUYER")} <= events
    assert all(isinstance(e["at"], int) for e in view["events"])
    shown = "dealId state title amount termsHash photos events entries openedAt answerBy decideBy"
    assert set(view) - {"http"} == set(shown.split())


def test_no_mediator_response_names_a_party_a_token_or_a_payment(world: World) -> None:
    case = world.case()
    pass_token = bearer("POST", f"/deals/{case.id}/handover-pass", case.buyer_token)["pass"]
    seen: list[dict[str, Any]] = [
        call("GET", "/mediation/disputes", session=world.mediator.session),
        case.read(world.mediator),
        case.rule(world.mediator, world.ruling("RELEASE")),
        case.read(world.mediator),
        call("GET", "/mediation/disputes", session=world.mediator.session),
    ]
    assert all(r["http"] == 200 for r in seen)
    wire = json.dumps(seen, ensure_ascii=False)
    hash_of = api._token_hash
    must_not_appear = {
        "seller account id": world.seller.id,
        "buyer account id": world.buyer.id,
        "mediator account id": world.mediator.id,
        "seller display name": world.seller.name,
        "buyer display name": world.buyer.name,
        "buyer email": ANA,
        "buyer email, masked": "an***@correo.com",
        "seller token": case.seller_token,
        "buyer token": case.buyer_token,
        "seller token hash": hash_of(case.seller_token),
        "buyer token hash": hash_of(case.buyer_token),
        "handover pass": pass_token,
        "handover pass hash": pass_hash(pass_token),
        "CoDi charge": case.qr,
    }
    for what, value in must_not_appear.items():
        assert value not in wire, what
    for key in ("charge", "qrString", "invite", "accountId", "email", "displayName", "tokens", "passHash"):
        assert f'"{key}"' not in wire, key


def test_a_closed_case_view_still_names_nobody(world: World) -> None:
    case = world.case()
    case.rule(world.mediator, world.ruling("REFUND"))
    world.env.drain(case.id)
    wire = json.dumps(case.read(world.mediator), ensure_ascii=False)
    for value in (world.seller.id, world.buyer.id, world.mediator.id, ANA, case.seller_token, case.qr):
        assert value not in wire
    assert '"state": "Closed"' in wire


def test_me_says_which_accounts_are_mediators(world: World) -> None:
    mine = call("GET", "/me", session=world.mediator.session)
    assert mine["http"] == 200 and mine["account"]["mediator"] is True
    assert "mediator" not in call("GET", "/me", session=world.seller.session)["account"]


def test_my_deals_flags_the_disputed_ones(world: World) -> None:
    case = world.case()
    plain = call("POST", "/deals", {"title": "Sin disputa", "amount": "10.00"}, session=world.seller.session)
    deals = {d["dealId"]: d for d in call("GET", "/me/deals", session=world.seller.session)["deals"]}
    assert deals[case.id]["disputed"] is True and deals[plain["dealId"]]["disputed"] is False
    case.rule(world.mediator, world.ruling("REFUND"))
    again = {d["dealId"]: d for d in call("GET", "/me/deals", session=world.buyer.session)["deals"]}
    assert again[case.id]["disputed"] is True


def _boot(monkeypatch: pytest.MonkeyPatch, mediators: str | None) -> None:
    _load_from_environment(monkeypatch, "100")
    if mediators is None:
        monkeypatch.delenv("MEDIATOR_ACCOUNT_IDS", raising=False)
    else:
        monkeypatch.setenv("MEDIATOR_ACCOUNT_IDS", mediators)


def test_a_cold_start_without_mediators_signs_deals_without_dispute_rules(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _boot(monkeypatch, None)
    assert wiring.get().mediators == {} and wiring.get().policy.disputes is None
    made = env.call("POST", "/deals", {"title": "Bici", "amount": "50.00"})
    loaded = env.store.load(made["dealId"])
    assert made["http"] == 201 and loaded is not None and loaded[0].policy.disputes is None


def test_a_cold_start_with_mediators_keeps_the_dispute_rules(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    x, y = "53QHSx5Ekt5xYswp4yWYaogtiNeowf_iKlDxavrIf8g", "F5Nd2Ayc9kdpBzPDCdbxLQT4HLh2zLk0m3-1s7lXlDc"
    ids = f"{'A' * 22}:{x},{'b' * 22}:{y}"
    _boot(monkeypatch, ids)
    assert wiring.get().mediators == {"A" * 22: {x}, "b" * 22: {y}} and wiring.get().policy.disputes is not None
    made = env.call("POST", "/deals", {"title": "Bici", "amount": "50.00"})
    loaded = env.store.load(made["dealId"])
    assert loaded is not None and loaded[0].policy.disputes == default_policy().disputes


def test_a_bad_id_stops_the_cold_start_and_names_the_fix(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _boot(monkeypatch, "not-an-account-id")  # no fingerprint: refused
    with pytest.raises(ValueError, match=r"-c mediators="):
        wiring.get()


def test_a_deal_made_with_no_mediators_cannot_be_disputed_for_its_whole_life(world: World) -> None:
    deps = wiring.get()
    wiring.use(replace(deps, policy=default_policy(disputes=False)))
    case = world.case(opening=False)
    r = apply(world.env.store, case.id, OPEN, "SELLER", world.env.clock[0])
    assert isinstance(r, Rejected) and r.code == "DISPUTES_OFF" and isinstance(case.state(), FundedInPerson)
    wiring.use(deps)  # a deploy that adds a mediator later does not change a deal already signed
    again = apply(world.env.store, case.id, OPEN, "SELLER", world.env.clock[0])
    assert isinstance(again, Rejected) and again.code == "DISPUTES_OFF"


def test_parse_mediators() -> None:
    a, b, c1, c2 = (
        "A" * 22,
        "b_-" + "c" * 19,
        "53QHSx5Ekt5xYswp4yWYaogtiNeowf_iKlDxavrIf8g",
        "F5Nd2Ayc9kdpBzPDCdbxLQT4HLh2zLk0m3-1s7lXlDc",
    )
    assert parse_mediators(None) == parse_mediators("") == parse_mediators("  ") == {}
    assert parse_mediators(f" {a}:{c1} , {b}:{c2} ") == {a: {c1}, b: {c2}}
    assert parse_mediators(f"{a}:{c1},{a}:{c2},{a}:{c1}") == {a: {c1, c2}}
    bad_ids = ("short", f"{a}", f"{a}:", f":{c1}", f"{a}:{c1}:{c2}", f"{a}:short", f"{a}:{'x' * 42}")
    bad_ids += (f"{a}:{'x' * 44}", f"{a}:{'x' * 22}", f"{a}:{'x' * 42}+", f"{a}:{'x' * 42}=", f"{a}:{'é' * 43}")
    bad_ids += ("A" * 21 + f":{c1}", "A" * 23 + f":{c1}", "é" * 22 + f":{c1}", f"{a}:{c1},", f"{a}:{c1},,{b}:{c2}")
    for bad in bad_ids:
        with pytest.raises(ValueError, match=r"-c mediators=<accountId>:<fingerprint>"):
            parse_mediators(bad)


def test_dev_mediator_adds_only_the_signed_in_account_to_the_list(env: Env) -> None:
    from dev_server import Dev

    deps = wiring.get()
    assert Dev.make_mediator("")[0] == 401 and Dev.make_mediator("nope")[0] == 401 and not deps.mediators
    _, ana = passkey_person(env, "Ana")
    assert Dev.make_mediator(ana.session) == (200, {"mediator": True})
    account = deps.accounts.get(ana.id)
    assert account is not None and deps.mediators == {
        ana.id: frozenset(fingerprint(c.public_key) for c in account.credentials)
    }
