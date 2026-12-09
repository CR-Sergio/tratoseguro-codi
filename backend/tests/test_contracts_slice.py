"""F-38 slice: the signing evidence commits with the state, on moto and the fakes."""

import pytest
from conftest import T0, Env

from trato.adapters.store import VersionConflict
from trato.domain.model import Changed, Ctx, Sign, SignEvidence
from trato.domain.transition import transition
from trato.service import Applied, apply


def evidence(name: str | None = "Ana Pérez", ip: str = "203.0.113.7") -> SignEvidence:
    return SignEvidence(True, name, ip, "UA/1", None)


def create(env: Env) -> tuple[str, str]:
    r = env.call("POST", "/deals", {"title": "Bici", "amount": "0.01"})
    return r["dealId"], env.call("GET", f"/deals/{r['dealId']}")["termsHash"]


def test_each_signature_is_one_item_with_its_evidence(env: Env) -> None:
    deal_id, h = create(env)
    assert env.store.signatures(deal_id) == {}
    assert isinstance(apply(env.store, deal_id, Sign(h, evidence()), "SELLER", T0 + 1), Applied)
    assert isinstance(apply(env.store, deal_id, Sign(h, evidence("Beto", "198.51.100.2")), "BUYER", T0 + 2), Applied)
    sigs = env.store.signatures(deal_id)
    assert set(sigs) == {"SELLER", "BUYER"}
    assert sigs["SELLER"]["name"] == "Ana Pérez" and sigs["SELLER"]["ip"] == "203.0.113.7"
    assert sigs["SELLER"]["agreed"] is True and sigs["SELLER"]["at"] == T0 + 1
    assert sigs["BUYER"]["userAgent"] == "UA/1" and sigs["BUYER"]["template"] == "LEGACY"
    assert sigs["BUYER"]["version"] == 0 and sigs["BUYER"]["termsHash"] == h


def test_a_repeated_signature_writes_nothing_more(env: Env) -> None:
    deal_id, h = create(env)
    apply(env.store, deal_id, Sign(h, evidence()), "SELLER", T0 + 1)
    before = env.store.signatures(deal_id)
    assert apply(env.store, deal_id, Sign(h, evidence("Otro")), "SELLER", T0 + 2).__class__.__name__ == "NoOp"
    assert env.store.signatures(deal_id) == before


def test_a_sign_that_loses_the_version_race_writes_no_signature(env: Env) -> None:
    deal_id, h = create(env)
    loaded = env.store.load(deal_id)
    assert loaded is not None
    stale = loaded[0]
    result = transition(stale, Sign(h, evidence()), Ctx(T0 + 1, "SELLER"))
    assert isinstance(result, Changed)
    apply(env.store, deal_id, Sign(h, evidence("Beto")), "BUYER", T0 + 1)
    with pytest.raises(VersionConflict):
        env.store.commit(stale, result, "Sign", "SELLER", T0 + 1, ())
    assert set(env.store.signatures(deal_id)) == {"BUYER"}
    assert env.store.signatures(deal_id)["BUYER"]["name"] == "Beto"
