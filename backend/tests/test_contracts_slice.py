"""F-38 slice: the signing evidence commits with the state, on moto and the fakes."""

import json
from typing import Any

import pytest
from conftest import T0, Env
from test_email_accounts import verified_account
from test_receipt import SECRETS, fund

from trato.adapters.fakes import FakeMailer
from trato.adapters.store import VersionConflict
from trato.domain.model import Changed, Ctx, Sign, SignEvidence
from trato.domain.transition import transition
from trato.handlers import api, wiring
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
    assert sigs["BUYER"]["userAgent"] == "UA/1" and sigs["BUYER"]["template"] == "GENERAL"
    assert sigs["BUYER"]["version"] == 1 and sigs["BUYER"]["termsHash"] == h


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


UA = "Mozilla/5.0 (Pruebas)"
ELECTRONICS = {
    "brand": "Apple",
    "model": "iPhone 13",
    "imei_or_serial": "490154203237518",
    "condition": "GOOD",
    "notes": "un rayón",
}
BODIES: dict[str, dict[str, Any]] = {
    "ELECTRONICS": {"category": "ELECTRONICS", "fields": ELECTRONICS},
    "TICKETS": {
        "category": "TICKETS",
        "fields": {"event": "Zoé", "event_date": "2026-12-20", "transfer": "APP"},
    },
    "BICYCLES": {
        "category": "BICYCLES",
        "title": "Bici rodada 29",
        "fields": {"serial": "wtu123456", "condition": "NEW"},
    },
    "GENERAL": {"category": "GENERAL", "title": "Silla", "fields": {}},
}


def raw_call(
    env: Env, method: str, path: str, body: dict[str, Any] | None = None, token: str = "", **extra: str
) -> dict[str, Any]:
    ip, ua, session = extra.get("ip", ""), extra.get("ua", UA), extra.get("session", "")
    headers = {"authorization": f"Bearer {token}"} if token else {}
    if session:
        headers["x-trato-session"] = session
    headers["user-agent"] = ua
    event = {"requestContext": {"http": {"method": method, "sourceIp": ip}}, "rawPath": path, "headers": headers}
    r = api.handler({**event, "body": json.dumps(body or {})})
    return {**json.loads(r["body"]), "http": r["statusCode"]}


def create_as(env: Env, body: dict[str, Any], **extra: str) -> dict[str, Any]:
    made = raw_call(env, "POST", "/deals", {"amount": "0.01", **body}, **extra)
    assert made["http"] == 201, made
    return made


def close(env: Env, made: dict[str, Any]) -> tuple[str, str, str]:
    deal_id, seller = made["dealId"], made["sellerToken"]
    buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})["buyerToken"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    sign = {"termsHash": h, "agreed": True}
    raw_call(env, "POST", f"/deals/{deal_id}/sign", {**sign, "name": "Ana Pérez"}, seller, ip="203.0.113.7")
    raw_call(
        env, "POST", f"/deals/{deal_id}/sign", {**sign, "name": "Beto Ruiz"}, buyer, ip="198.51.100.2", ua="Otro/2"
    )
    env.drain(deal_id)
    env.clock[0] += 1000
    fund(env, deal_id, buyer)
    pass_token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    env.call("POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, seller)
    env.drain(deal_id)
    return deal_id, seller, buyer


@pytest.mark.parametrize("category", list(BODIES))
def test_each_category_runs_to_closed_with_its_sealed_text(env: Env, category: str) -> None:
    made = create_as(env, BODIES[category])
    assert made["contract"]["category"] == category and made["contract"]["sealed"] is True
    deal_id, seller, buyer = close(env, made)
    seen = {t: env.call("GET", f"/deals/{deal_id}", token=t) for t in (seller, buyer)}
    assert seen[seller]["state"] == "Closed"
    assert seen[seller]["contract"] == seen[buyer]["contract"] == made["contract"]
    assert seen[seller]["receipt"] == seen[buyer]["receipt"]
    sigs = seen[buyer]["receipt"]["signatures"]
    assert [(s["party"], s["name"], s["agreed"], s["template"], s["version"]) for s in sigs] == [
        ("SELLER", "Ana Pérez", True, category, 1),
        ("BUYER", "Beto Ruiz", True, category, 1),
    ]


def test_a_title_and_an_amount_alone_make_a_sealed_general_contract(env: Env) -> None:
    made = env.call("POST", "/deals", {"title": "Silla", "amount": "10.00"})
    assert made["http"] == 201
    c = made["contract"]
    assert (c["category"], c["version"], c["sealed"]) == ("GENERAL", 1, True)
    assert c["summary"].startswith("Silla por $10.00") and c["clauses"][0] == "Quien vende entrega Silla."
    deal_id, token = made["dealId"], made["sellerToken"]
    buyer = env.call("POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})["buyerToken"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, token)
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, buyer)
    sigs = env.store.signatures(deal_id)
    assert all(s["agreed"] is False and s["name"] is None for s in sigs.values()) and len(sigs) == 2


def test_each_sig_item_holds_the_ip_agent_name_and_checkbox_and_the_receipt_hides_them(env: Env) -> None:
    deal_id, seller, buyer = close(env, create_as(env, BODIES["GENERAL"]))
    sigs = env.store.signatures(deal_id)
    assert (sigs["SELLER"]["ip"], sigs["SELLER"]["userAgent"]) == ("203.0.113.7", UA)
    assert (sigs["BUYER"]["ip"], sigs["BUYER"]["userAgent"], sigs["BUYER"]["name"]) == (
        "198.51.100.2",
        "Otro/2",
        "Beto Ruiz",
    )
    assert sigs["SELLER"]["agreed"] is True and sigs["SELLER"]["accountId"] is None
    for token in (seller, buyer):
        view = env.call("GET", f"/deals/{deal_id}", token=token)
        flat = json.dumps(view)
        assert "203.0.113.7" not in flat and "198.51.100.2" not in flat and "Otro/2" not in flat and UA not in flat
        assert not any(word in repr(view["receipt"]).lower() for word in SECRETS)


def test_a_session_signer_without_a_party_token_records_the_account(env: Env) -> None:
    session = verified_account(env, "ana@correo.com", "una contraseña larga")
    made = create_as(env, BODIES["GENERAL"], session=session)
    deal_id = made["dealId"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    signed = raw_call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h, "agreed": True}, session=session)
    assert signed["http"] == 200, signed
    assert env.store.signatures(deal_id)["SELLER"]["accountId"]
    with_token = raw_call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, made["sellerToken"], session=session)
    assert with_token.get("noop") == "DUPLICATE_FACT"


def test_the_sign_body_is_recorded_as_it_arrives(env: Env) -> None:
    made = create_as(env, BODIES["GENERAL"])
    deal_id, h = made["dealId"], env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    for bad in ("A", "x" * 81, "Ana 3", "Ana\u202eX", 7, ["Ana"]):
        r = raw_call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h, "name": bad}, made["sellerToken"])
        assert r["http"] == 400 and r["error"] == "NAME_INVALID", bad
    assert env.store.signatures(deal_id) == {}
    r = raw_call(
        env,
        "POST",
        f"/deals/{deal_id}/sign",
        {"termsHash": h, "agreed": "yes", "name": "  Ana   O'Neil-Ruiz Jr. "},
        made["sellerToken"],
    )
    assert r["http"] == 200
    item = env.store.signatures(deal_id)["SELLER"]
    assert item["agreed"] is False and item["name"] == "Ana O'Neil-Ruiz Jr."


def test_create_refuses_what_the_template_refuses_and_names_every_field(env: Env) -> None:
    r = raw_call(env, "POST", "/deals", {"amount": "1.00", "category": "VEHICLES"})
    assert r["http"] == 400 and r["error"] == "CATEGORY_INVALID"
    r = raw_call(env, "POST", "/deals", {"amount": "1.00", "category": "ELECTRONICS", "fields": []})
    assert r["http"] == 400 and r["error"] == "FIELDS_INVALID"
    bad = {"brand": "", "imei_or_serial": "490154203237517", "extra": 1, "notes": "mira www.x.mx"}
    r = raw_call(env, "POST", "/deals", {"amount": "1.00", "category": "ELECTRONICS", "fields": bad})
    assert r["http"] == 400 and r["error"] == "FIELDS_INVALID"
    assert r["fields"] == {
        "extra": "UNKNOWN_FIELD",
        "brand": "REQUIRED",
        "model": "REQUIRED",
        "imei_or_serial": "IMEI_CHECK",
        "condition": "REQUIRED",
        "notes": "HAS_LINK",
    }
    typed = raw_call(
        env, "POST", "/deals", {"amount": "1.00", "category": "ELECTRONICS", "title": "Mío", "fields": ELECTRONICS}
    )
    assert typed["http"] == 400 and typed["error"] == "TITLE_INVALID"
    for title in ("", "x" * 81, "mira http://x.mx"):
        r = raw_call(env, "POST", "/deals", {"amount": "1.00", "title": title})
        assert r["http"] == 400 and r["error"] == "TITLE_INVALID", title


def test_the_template_route_lists_the_newest_versions_without_a_token(env: Env) -> None:
    r = raw_call(env, "GET", "/deals/templates")
    assert r["http"] == 200 and r["today"] == "2025-12-05" and r["meetBy"] == "2025-12-07"
    assert [t["category"] for t in r["templates"]] == ["ELECTRONICS", "TICKETS", "BICYCLES", "GENERAL"]
    electronics = r["templates"][0]
    assert electronics["askTitle"] is False and r["templates"][3]["askTitle"] is True
    imei = next(f for f in electronics["fields"] if f["key"] == "imei_or_serial")
    assert imei["required"] is True and imei["help"] == "Marca *#06# para verlo."
    minutes = next(f for f in electronics["fields"] if f["key"] == "inspect_minutes")
    assert (minutes["min"], minutes["max"], minutes["default"]) == (5, 60, 15)
    condition = next(f for f in electronics["fields"] if f["key"] == "condition")
    assert condition["options"][0] == {"value": "NEW", "label": "Nuevo"}


def test_a_deal_proposed_before_contracts_shows_the_legacy_text_unsealed(env: Env) -> None:
    from dataclasses import replace

    made = create_as(env, BODIES["GENERAL"])
    loaded = env.store.load(made["dealId"])
    assert loaded is not None
    legacy = replace(loaded[0], terms=replace(loaded[0].terms, contract=None))
    view = api.view(legacy, "SELLER")["contract"]
    assert view["sealed"] is False and view["category"] is None and view["summary"] is None
    assert len(view["clauses"]) == 4 and "No forman parte de la huella" in view["note"]


def test_the_receipt_mail_holds_the_signed_text_both_names_and_one_link(env: Env) -> None:
    ana = verified_account(env, "ana@correo.com", "una contraseña larga")
    beto = verified_account(env, "beto@correo.com", "una contraseña larga")
    made = create_as(env, BODIES["ELECTRONICS"], session=ana)
    env.drain(made["dealId"])
    joined = raw_call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=beto)
    assert joined["http"] == 201
    mailer = wiring.get().mailer
    assert isinstance(mailer, FakeMailer)
    mailer.sent.clear()
    deal_id = made["dealId"]
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    for who, token in (("Ana Pérez", made["sellerToken"]), ("Beto Ruiz", joined["buyerToken"])):
        body = {"termsHash": h, "agreed": True, "name": who}
        assert raw_call(env, "POST", f"/deals/{deal_id}/sign", body, token)["http"] == 200
    env.drain(deal_id)
    fund(env, deal_id, joined["buyerToken"])
    pass_token = env.call("POST", f"/deals/{deal_id}/handover-pass", {}, joined["buyerToken"])["pass"]
    env.call("POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, made["sellerToken"])
    env.drain(deal_id)
    receipts = [m for m in mailer.sent if m.subject.startswith("Tu comprobante del trato")]
    assert sorted(m.to for m in receipts) == ["ana@correo.com", "beto@correo.com"]
    clauses = env.call("GET", f"/deals/{deal_id}", token=made["sellerToken"])["contract"]["clauses"]
    for m in receipts:
        assert all(c in m.body for c in clauses) and h in m.body
        assert "Ana Pérez" in m.body and "Beto Ruiz" in m.body and "marcó «Leí el trato y estoy de acuerdo»" in m.body
        assert m.body.count("http") == 1 and f"/#/trato/{deal_id}" in m.body and m.code == ""
        for secret in (made["sellerToken"], joined["buyerToken"], made["invite"], pass_token, "203.0.113", UA):
            assert secret not in m.body
        assert ("beto@correo.com" if m.to == "ana@correo.com" else "ana@correo.com") not in m.body


def test_ops_shows_the_contract_and_each_signatures_evidence(env: Env) -> None:
    from trato import ops

    deal_id, _, _ = close(env, create_as(env, BODIES["GENERAL"]))
    lines: list[str] = []
    assert ops.main([deal_id], env.store, lines.append) == 0
    text = "\n".join(lines)
    assert "contract: GENERAL v1" in text
    assert "signed SELLER" in text and "name='Ana Pérez' agreed=True template=GENERAL v1 ip='203.0.113.7'" in text
    assert "signed BUYER" in text and "agent='Otro/2'" in text
    legacy = env.call("POST", "/deals", {"title": "Vieja", "amount": "1.00"})["dealId"]
    loaded = env.store.load(legacy)
    assert loaded is not None
    from dataclasses import replace

    old = replace(loaded[0], terms=replace(loaded[0].terms, contract=None))
    assert "contract: LEGACY" in "\n".join(ops.deal_lines(env.store, old))
