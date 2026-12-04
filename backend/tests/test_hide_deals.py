"""Hiding a deal (docs/design/email-accounts-and-hiding.md section 2) through `api.handler` on moto."""

import json
from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up

from trato.handlers.wiring import default_policy

MONEY_HELD = ("AwaitingFunds", "FundedInPerson", "Settling")
HIDEABLE = ("Proposed", "PartiallySigned", "Closed", "Expired")


class Pair:
    """A seller and a buyer, both with accounts, on one deal that we walk through the states."""

    def __init__(self, env: Env) -> None:
        self.env = env
        self.seller = sign_up(env, Authenticator(), "Vendedor")["session"]
        self.buyer = sign_up(env, Authenticator(), "Comprador")["session"]
        made = call(env, "POST", "/deals", {"title": "Guitarra", "amount": "50.00"}, session=self.seller)
        self.id: str = made["dealId"]
        self.invite: str = made["invite"]

    def state(self) -> str:
        return str(call(self.env, "GET", f"/deals/{self.id}")["state"])

    def join(self) -> None:
        joined = call(self.env, "POST", f"/deals/{self.id}/join", {"invite": self.invite}, session=self.buyer)
        assert joined["http"] == 201 and joined["linked"]

    def sign(self, who: str) -> None:
        h = call(self.env, "GET", f"/deals/{self.id}")["termsHash"]
        assert call(self.env, "POST", f"/deals/{self.id}/sign", {"termsHash": h}, session=who)["http"] == 200

    def reach(self, state: str) -> None:
        env = self.env
        if state == "Proposed":
            return
        self.join()
        self.sign(self.seller)
        if state == "PartiallySigned":
            return
        self.sign(self.buyer)
        if state == "Expired":
            env.clock[0] += default_policy().funding_ttl_ms + 1
            env.drain(self.id)
            return
        env.drain(self.id)
        if state == "AwaitingFunds":
            return
        qr = call(env, "GET", f"/deals/{self.id}", session=self.buyer)["charge"]["qrId"]
        assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200
        if state == "FundedInPerson":
            return
        pass_token = call(env, "POST", f"/deals/{self.id}/handover-pass", {}, session=self.buyer)["pass"]
        call(env, "POST", f"/deals/{self.id}/handover", {"pass": pass_token}, session=self.seller)
        if state == "Settling":
            return
        env.drain(self.id)


def ids(env: Env, session: str, hidden: bool = False) -> list[str]:
    path = "/me/deals?hidden=1" if hidden else "/me/deals"
    event = {
        "requestContext": {"http": {"method": "GET"}},
        "rawPath": "/me/deals",
        "headers": {"x-trato-session": session},
        "queryStringParameters": {"hidden": "1"} if hidden else None,
    }
    from trato.handlers import api

    r = api.handler(event)
    assert r["statusCode"] == 200, path
    return [d["dealId"] for d in json.loads(r["body"])["deals"]]


def hide(env: Env, session: str, deal_id: str) -> dict[str, Any]:
    return call(env, "POST", f"/me/deals/{deal_id}/hide", session=session)


def snapshot(env: Env, deal_id: str) -> tuple[Any, ...]:
    """Everything the deal owns: its row, ledger and audit, as stored."""
    meta = env.store.db.get_item(
        TableName=env.store.table, Key={"pk": {"S": f"DEAL#{deal_id}"}, "sk": {"S": "META"}}, ConsistentRead=True
    )["Item"]
    return (json.dumps(meta, sort_keys=True), env.store.ledger(deal_id), env.store.events(deal_id))


def test_hide_and_unhide_move_a_deal_between_the_lists(env: Env) -> None:
    p = Pair(env)
    assert ids(env, p.seller) == [p.id] and ids(env, p.seller, hidden=True) == []
    assert hide(env, p.seller, p.id)["http"] == 200
    assert ids(env, p.seller) == [] and ids(env, p.seller, hidden=True) == [p.id]
    assert hide(env, p.seller, p.id)["http"] == 200  # twice is fine
    assert call(env, "POST", f"/me/deals/{p.id}/unhide", session=p.seller)["http"] == 200
    assert ids(env, p.seller) == [p.id] and ids(env, p.seller, hidden=True) == []


@pytest.mark.parametrize("state", MONEY_HELD)
def test_a_deal_that_can_hold_money_cannot_be_hidden(env: Env, state: str) -> None:
    p = Pair(env)
    p.reach(state)
    assert p.state() == state
    refused = hide(env, p.seller, p.id)
    assert refused["http"] == 409 and refused["error"] == "MONEY_HELD"
    assert ids(env, p.seller) == [p.id] and ids(env, p.seller, hidden=True) == []


@pytest.mark.parametrize("state", HIDEABLE)
def test_every_other_state_can_be_hidden(env: Env, state: str) -> None:
    p = Pair(env)
    p.reach(state)
    assert p.state() == state
    assert hide(env, p.seller, p.id)["http"] == 200
    assert ids(env, p.seller) == []


def test_a_hidden_proposed_deal_comes_back_when_the_buyer_joins(env: Env) -> None:
    p = Pair(env)
    assert hide(env, p.seller, p.id)["http"] == 200 and ids(env, p.seller) == []
    p.join()
    assert ids(env, p.seller) == [p.id] and ids(env, p.seller, hidden=True) == []


def test_hiding_changes_nothing_of_the_deal_or_the_other_partys_view(env: Env) -> None:
    p = Pair(env)
    p.reach("PartiallySigned")
    before, theirs = snapshot(env, p.id), call(env, "GET", "/me/deals", session=p.buyer)
    assert hide(env, p.seller, p.id)["http"] == 200
    assert snapshot(env, p.id) == before
    assert call(env, "GET", "/me/deals", session=p.buyer) == theirs
    assert ids(env, p.buyer) == [p.id]


def test_a_session_cannot_hide_a_deal_it_is_not_linked_to(env: Env) -> None:
    p = Pair(env)
    stranger = sign_up(env, Authenticator(), "Otro")["session"]
    assert hide(env, stranger, p.id)["http"] == 404
    assert call(env, "POST", f"/me/deals/{p.id}/unhide", session=stranger)["http"] == 404
    assert ids(env, p.seller) == [p.id] and ids(env, stranger, hidden=True) == []
    assert call(env, "POST", f"/me/deals/{p.id}/hide")["http"] == 401


def test_a_hidden_deal_comes_back_when_it_changes(env: Env) -> None:
    p = Pair(env)
    p.join()
    assert hide(env, p.seller, p.id)["http"] == 200 and ids(env, p.seller) == []
    p.sign(p.buyer)  # the version moves after it was hidden
    assert ids(env, p.seller) == [p.id] and ids(env, p.seller, hidden=True) == []
