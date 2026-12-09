"""F-38 round 2: guards the first suite let break (M numbers are the review's mutations), and the review's findings."""

import json
import unicodedata
from dataclasses import replace
from typing import Any

import pytest
from conftest import T0, Env
from test_contracts_slice import BODIES, create_as, raw_call
from test_email_accounts import verified_account
from test_receipt import fund

from trato.adapters.fakes import FakeMailer
from trato.adapters.store import VersionConflict
from trato.domain.contract_fields import Bounds, clean_text, has_link
from trato.domain.model import Changed, RecordSignature, SignEvidence
from trato.domain.money import Mxn
from trato.domain.templates import LEGACY_CLAUSES, LEGACY_NOTE, TEMPLATES, FieldErrors, draft
from trato.handlers import accounts_routes, wiring

IP_S, IP_B, UA_S, UA_B = "203.0.113.7", "198.51.100.2", "SellerPhone/9.9 (Pruebas)", "BuyerPhone/8.8 (Pruebas)"
RECEIPT_SUBJECT = "Tu comprobante del trato"


def receipts() -> list[Any]:
    mailer = wiring.get().mailer
    assert isinstance(mailer, FakeMailer)
    return [m for m in mailer.sent if m.subject.startswith(RECEIPT_SUBJECT)]


def parties(env: Env, body: dict[str, Any]) -> dict[str, Any]:
    """A deal whose seller and buyer both have a linked, verified account (so the RECEIPT mail goes out)."""
    ana = verified_account(env, "vendedora@ejemplo.test", "una contraseña larga")
    beto = verified_account(env, "comprador@ejemplo.test", "una contraseña larga")
    made = create_as(env, body, session=ana)
    joined = raw_call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]}, session=beto)
    assert joined["http"] == 201, joined
    return {
        "id": made["dealId"],
        "seller": made["sellerToken"],
        "buyer": joined["buyerToken"],
        "ana": ana,
        "beto": beto,
    }


def test_gap_a_stranger_never_reads_the_contract(env: Env) -> None:  # M26
    made = create_as(env, {"category": "GENERAL", "title": "Silla", "fields": {"meet_place": "Plaza de prueba"}})
    assert "contract" not in env.call("GET", f"/deals/{made['dealId']}")


def test_gap_nothing_claims_a_box_or_a_name_the_signer_did_not_give(env: Env) -> None:  # M18 M20 M24
    d = parties(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{d['id']}")["termsHash"]
    assert raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, d["seller"])["http"] == 200
    body = {"termsHash": h, "agreed": True, "name": "Beto Prueba"}
    assert raw_call(env, "POST", f"/deals/{d['id']}/sign", body, d["buyer"])["http"] == 200
    env.drain(d["id"])
    fund(env, d["id"], d["buyer"])
    pass_token = env.call("POST", f"/deals/{d['id']}/handover-pass", {}, d["buyer"])["pass"]
    env.call("POST", f"/deals/{d['id']}/handover", {"pass": pass_token}, d["seller"])
    env.drain(d["id"])
    seller = env.call("GET", f"/deals/{d['id']}", token=d["buyer"])["receipt"]["signatures"][0]
    assert (seller["party"], seller["agreed"], seller["name"]) == ("SELLER", False, None)
    for m in receipts():
        line = next(x for x in m.body.splitlines() if x.startswith("Quien vende:"))
        assert line.startswith("Quien vende: sin nombre,") and "marcó" not in line, line


def test_gap_the_mail_and_the_receipt_hide_a_real_ip_and_account(env: Env) -> None:  # M19 M22
    d = parties(env, BODIES["GENERAL"])
    account = accounts_routes.session_account({"x-trato-session": d["beto"]})
    h = env.call("GET", f"/deals/{d['id']}")["termsHash"]
    raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, d["seller"], ip=IP_S, ua=UA_S)
    raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, "", ip=IP_B, ua=UA_B, session=d["beto"])
    env.drain(d["id"])
    fund(env, d["id"], d["buyer"])
    pass_token = env.call("POST", f"/deals/{d['id']}/handover-pass", {}, d["buyer"])["pass"]
    env.call("POST", f"/deals/{d['id']}/handover", {"pass": pass_token}, d["seller"])
    env.drain(d["id"])
    seen = [m.body for m in receipts()] + [json.dumps(env.call("GET", f"/deals/{d['id']}", token=d["seller"]))]
    for text in seen:
        assert IP_S not in text and IP_B not in text and str(account) not in text


def test_gap_a_second_record_for_one_party_cannot_overwrite_its_sig_item(env: Env) -> None:  # M11
    made = create_as(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    raw_call(env, "POST", f"/deals/{made['dealId']}/sign", {"termsHash": h, "name": "Ana Prueba"}, made["sellerToken"])
    loaded = env.store.load(made["dealId"])
    assert loaded is not None
    deal = loaded[0]
    forged = RecordSignature("SELLER", h, "GENERAL", 1, SignEvidence(True, "Otra Persona", "192.0.2.1", "x", None), T0)
    with pytest.raises(VersionConflict):
        env.store.commit(deal, Changed(deal.state, "Signed", (forged,)), "Sign", "SELLER", T0, ())
    assert env.store.signatures(made["dealId"])["SELLER"]["name"] == "Ana Prueba"


def test_gap_the_user_agent_is_cut_at_300(env: Env) -> None:  # M29
    made = create_as(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    raw_call(env, "POST", f"/deals/{made['dealId']}/sign", {"termsHash": h}, made["sellerToken"], ua="U" * 1000)
    assert len(env.store.signatures(made["dealId"])["SELLER"]["userAgent"]) == 300


def test_gap_a_token_signer_with_a_session_records_no_account(env: Env) -> None:  # M30
    d = parties(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{d['id']}")["termsHash"]
    raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, d["seller"], session=d["ana"])
    assert env.store.signatures(d["id"])["SELLER"]["accountId"] is None


def test_gap_http_alone_is_a_link() -> None:  # M35
    assert clean_text("paga en http//pago-trato.mx", 80) == (None, "HAS_LINK")
    # No dot and no domain, so only the "http" mark can refuse it.
    assert clean_text("paga por http", 80) == (None, "HAS_LINK")


def test_gap_released_labels_and_the_legacy_text_are_pinned() -> None:  # M50 M51 M52
    labels = {k: t.label for k, t in TEMPLATES.items()}
    assert labels == {
        ("ELECTRONICS", 1): "Electrónica",
        ("TICKETS", 1): "Boletos",
        ("BICYCLES", 1): "Bicicleta",
        ("GENERAL", 1): "Otra cosa",
    }
    assert LEGACY_CLAUSES == (
        "La entrega es en persona. Quien compra revisa el artículo ahí mismo.",
        "Quien compra paga con CoDi y el dinero queda guardado. Nadie lo puede mover.",
        "Si todo cuadra, quien vende escanea el QR de quien compra y recibe su dinero.",
        "Si no se ven antes del plazo, el dinero regresa completo a quien compra.",
    )
    assert LEGACY_NOTE == (
        "Estas son las condiciones que la app mostraba al firmar. No forman parte de la huella: "
        "la huella sella el título, el monto, la entrega y las fotos."
    )


def test_gap_a_legacy_mail_head_never_shows_a_version(env: Env) -> None:  # M25
    from trato.handlers import receipt

    d = parties(env, BODIES["GENERAL"])
    for who in ("seller", "buyer"):
        h = env.call("GET", f"/deals/{d['id']}")["termsHash"]
        raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, d[who])
    env.drain(d["id"])
    fund(env, d["id"], d["buyer"])
    pass_token = env.call("POST", f"/deals/{d['id']}/handover-pass", {}, d["buyer"])["pass"]
    env.call("POST", f"/deals/{d['id']}/handover", {"pass": pass_token}, d["seller"])
    env.drain(d["id"])
    loaded = env.store.load(d["id"])
    assert loaded is not None
    legacy = replace(loaded[0], terms=replace(loaded[0].terms, contract=None))
    assert "versión" not in receipt.mail_text(legacy).splitlines()[0]


def test_gap_an_accented_legacy_title_and_a_contract_deal_keep_their_hashes() -> None:  # M56 M57
    from builders import new_deal

    from trato.domain.contract_fields import Bounds
    from trato.domain.money import Mxn
    from trato.domain.templates import Drafted, draft
    from trato.domain.transition import terms_hash

    d = new_deal()
    accented = replace(d, terms=replace(d.terms, title="Bicicleta montaña ñ"))
    assert terms_hash(accented) == "1629ce7366e1d968000fa9f26877dbfa56bd0564de5f6bb42d598354277ed667"  # main f7ed55e
    made = draft("GENERAL", {"condition": "GOOD"}, "Bici rodada 29", Mxn(150000), Bounds("2026-12-08", "2026-12-11"))
    assert isinstance(made, Drafted)
    sealed = replace(d, terms=replace(d.terms, contract=made.contract))
    assert terms_hash(sealed) == "076db4498247bd5a5df3110b04fab59ad513283232e050887863b7496b9bb639"


# ---------------------------------------------------------------- item 4: invisible characters and HTML
INVISIBLE = ("͏", "️", "᠋", "឴", "ㅤ", "ᅟ", "⠀", "ﾠ", "\U000e0100")


@pytest.mark.parametrize("ch", INVISIBLE, ids=lambda c: f"U+{ord(c):04X}")
def test_an_invisible_character_is_not_text(ch: str) -> None:
    assert clean_text(f"Sil{ch}la", 80) == (None, "NOT_TEXT")


@pytest.mark.parametrize("raw", ["<b>NUEVO</b>", "a < b", "5 > 3", '<a href="x">y</a>'])
def test_angle_brackets_are_not_text(raw: str) -> None:
    assert clean_text(raw, 80) == (None, "NOT_TEXT")


# ---------------------------------------------------------------- item 1: links without a scheme
LINKS = [
    "paga el apartado en pago-trato.mx/qr",
    "fotos en bit.ly/3xYzAb",
    "escribeme wa.me/5215550000000",
    "ｗｗｗ．pago-trato．mx",
    "www。pago-trato。mx",
    "ｈｔｔｐｓ：／／pago-trato.mx",
    "h t t p s : / / pago-trato . mx",
    "www .pago-trato.mx",
    "w w w . pago-trato.mx",
    "mailto:pagos@pago-trato.mx",
    "mailto :pagos",
    "pagos@pago-trato.mx",
    "pagos＠pago-trato．mx",
    "paga en http//pago-trato.mx",
    "HTTPS://X",
]
PLAIN = [
    "Incluye cargador. Sin caja.",
    "Talla M, rodada 29.",
    "Batería al 87 %.",
    "Sección B, fila 12, asiento 7.",
    "2.5 kg",
    "S.A. de C.V.",
    "No. 12, Col. Centro",
    "Dr. Martens",
    "a.m.",
    "Se entrega a las 10 a.m. en la plaza.",
]


@pytest.mark.parametrize("raw", LINKS)
def test_a_link_in_any_spelling_is_refused(raw: str) -> None:
    assert has_link(raw)
    assert clean_text(raw, 80) == (None, "HAS_LINK")


def test_an_invisible_joiner_does_not_hide_a_link() -> None:
    assert has_link("ww\u200dw.pago-trato.mx")
    assert clean_text("ww\u200dw.pago-trato.mx", 80)[1] is not None


@pytest.mark.parametrize("raw", PLAIN)
def test_ordinary_text_is_not_a_link(raw: str) -> None:
    assert not has_link(raw)
    assert clean_text(raw, 80) == (raw, None)


@pytest.mark.parametrize("raw", LINKS)
def test_a_link_never_reaches_a_drafted_contract(raw: str) -> None:
    made = draft("GENERAL", {"notes": raw}, "Silla", Mxn(10000), Bounds("2026-12-08", "2026-12-11"))
    assert isinstance(made, FieldErrors)
    assert dict(made.fields) == {"notes": "HAS_LINK"}


# ---------------------------------------------------------------- item 6: notes that end in "www"
def test_notes_ending_in_www_do_not_make_a_link_with_the_clause_dot() -> None:
    made = draft("GENERAL", {"notes": "ver www"}, "Silla", Mxn(10000), Bounds("2026-12-08", "2026-12-11"))
    assert isinstance(made, FieldErrors) or not any(has_link(c) for c in made.contract.clauses)


# ---------------------------------------------------------------- item 5: the signer's name
def test_a_name_typed_in_nfd_is_accepted_and_stored_in_nfc(env: Env) -> None:
    made = create_as(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    nfd = unicodedata.normalize("NFD", "José Pérez")
    r = raw_call(env, "POST", f"/deals/{made['dealId']}/sign", {"termsHash": h, "name": nfd}, made["sellerToken"])
    assert r["http"] == 200, r
    assert env.store.signatures(made["dealId"])["SELLER"]["name"] == "José Pérez"


@pytest.mark.parametrize("name", ["ㅤㅤ", "AnaㅤRuiz", "Anaᅟ Ruiz", "Ana͏ Ruiz"])
def test_a_name_with_invisible_letters_is_refused(env: Env, name: str) -> None:
    made = create_as(env, BODIES["GENERAL"])
    h = env.call("GET", f"/deals/{made['dealId']}")["termsHash"]
    r = raw_call(env, "POST", f"/deals/{made['dealId']}/sign", {"termsHash": h, "name": name}, made["sellerToken"])
    assert (r["http"], r["error"]) == (400, "NAME_INVALID")


# ---------------------------------------------------------------- item 2: a meeting before the refund deadline
def test_the_last_meeting_day_ends_before_the_refund_deadline(env: Env) -> None:
    from trato.handlers import contracts

    deadline_day = contracts.stamp(env.clock[0] + wiring.get().policy.meetup_ttl_ms)[:10]
    last = raw_call(env, "GET", "/deals/templates")["meetBy"]
    assert last < deadline_day  # any time of day on `last` is before the deadline, even if paid at once
    assert last == "2025-12-07"
    ok = {"category": "GENERAL", "title": "Silla", "fields": {"meet_date": last, "meet_time": "23:59"}}
    assert raw_call(env, "POST", "/deals", {"amount": "0.01", **ok})["http"] == 201
    late = {**ok, "fields": {"meet_date": deadline_day}}
    r = raw_call(env, "POST", "/deals", {"amount": "0.01", **late})
    assert (r["http"], r["fields"]["meet_date"]) == (400, "OUT_OF_RANGE")


# ---------------------------------------------------------------- item 3: the legacy RECEIPT mail
def test_a_legacy_receipt_mail_does_not_call_the_clauses_signed_text(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    from trato.domain.model import Notify
    from trato.handlers import outbox

    d = parties(env, BODIES["GENERAL"])
    for who in ("seller", "buyer"):
        h = env.call("GET", f"/deals/{d['id']}")["termsHash"]
        raw_call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, d[who])
    env.drain(d["id"])
    fund(env, d["id"], d["buyer"])
    pass_token = env.call("POST", f"/deals/{d['id']}/handover-pass", {}, d["buyer"])["pass"]
    env.call("POST", f"/deals/{d['id']}/handover", {"pass": pass_token}, d["seller"])
    env.drain(d["id"])
    sealed_mails = len(receipts())
    assert sealed_mails == 2 and "Este es el contrato que los dos firmaron" in receipts()[0].body
    deps = wiring.get()
    loaded = deps.store.load(d["id"])
    assert loaded is not None
    legacy = replace(loaded[0], terms=replace(loaded[0].terms, contract=None))
    monkeypatch.setattr(deps.store, "load", lambda _id: (legacy, loaded[1]))
    outbox._notify(deps, d["id"], Notify("BUYER", "RECEIPT"))
    body = receipts()[sealed_mails].body
    assert LEGACY_NOTE in body
    assert "firmaron" not in body.split(LEGACY_NOTE)[0]
