"""B-9: the text both parties sign must be the text the hash seals, and the receipt must show that text.

Before F-38 every deal showed the same clauses from web/app.js, the terms hash left them out, and the receipt
could not tell a party what they had agreed to. This test reaches everything through the API, so it loads on
the base commit and fails there."""

from dataclasses import replace
from typing import Any

import pytest
from conftest import Env
from test_receipt import release

from trato.domain.transition import terms_hash


def create(env: Env, notes: str) -> dict[str, Any]:
    body = {"title": "Bici rodada 29", "amount": "0.01", "fields": {"condition": "GOOD", "notes": notes}}
    made = env.call("POST", "/deals", body)
    assert made["http"] == 201, made
    return made


def test_the_hash_of_two_deals_differs_when_only_the_text_differs(env: Env) -> None:
    plain, scratched = create(env, "llanta nueva"), create(env, "un rayón en el cuadro")
    assert plain["contract"]["clauses"] != scratched["contract"]["clauses"]
    seen = {env.call("GET", f"/deals/{d['dealId']}")["termsHash"] for d in (plain, scratched)}
    assert len(seen) == 2


def test_the_view_shows_the_stored_clauses_the_hash_seals(env: Env) -> None:
    made = create(env, "llanta nueva")
    shown = env.call("GET", f"/deals/{made['dealId']}", token=made["sellerToken"])["contract"]
    assert shown["sealed"] is True and shown["clauses"] and "llanta nueva" in " ".join(shown["clauses"])
    loaded = env.store.load(made["dealId"])
    assert loaded is not None
    deal = loaded[0]
    assert deal.terms.contract is not None and list(deal.terms.contract.clauses) == shown["clauses"]
    sealed = env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    assert terms_hash(deal) == sealed
    edited = replace(deal.terms.contract, clauses=(*deal.terms.contract.clauses[:-1], "Otra cosa."))
    assert terms_hash(replace(deal, terms=replace(deal.terms, contract=edited))) != sealed


def test_the_receipt_keeps_the_signed_clauses_when_the_templates_change(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    deal_id, seller, buyer = release(env)
    before = {t: env.call("GET", f"/deals/{deal_id}", token=t) for t in (seller, buyer)}
    monkeypatch.setattr("trato.domain.templates.TEMPLATES", {})
    for token, first in before.items():
        now = env.call("GET", f"/deals/{deal_id}", token=token)
        assert now["contract"]["clauses"] == first["contract"]["clauses"] and now["contract"]["sealed"] is True
        assert now["receipt"]["termsHash"] == first["receipt"]["termsHash"]
    assert before[seller]["contract"] == before[buyer]["contract"]
    assert before[seller]["receipt"] == before[buyer]["receipt"]
