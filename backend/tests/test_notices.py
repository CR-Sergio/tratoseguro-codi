"""F-22: deal notices by email. Copy is pure; delivery runs through the outbox on moto with FakeMailer."""

from typing import Any, get_args

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up
from test_email_accounts import verified_account

from trato.adapters.fakes import FakeMailer
from trato.domain.model import NotifyTemplate
from trato.domain.money import Mxn
from trato.handlers import wiring
from trato.notices import FOOTER, compose

ANA, BETO = "ana@correo.com", "beto@correo.com"
PW = "una contraseña larga"
LINK = "http://localhost:8787/#/trato/abc"


def mailer() -> FakeMailer:
    m = wiring.get().mailer
    assert isinstance(m, FakeMailer)
    return m


@pytest.mark.parametrize("template", get_args(NotifyTemplate))
def test_every_template_has_title_amount_and_link(template: NotifyTemplate) -> None:
    subject, body = compose(template, "Guitarra", Mxn(123450), LINK)
    assert subject and "Guitarra" in body and "$1,234.50" in body and LINK in body and FOOTER in body
    assert body.count("http") == 1


def test_late_funds_says_money_goes_back_to_whoever_paid() -> None:
    assert "regresa a quien lo pagó" in compose("LATE_FUNDS", "x", Mxn(100), LINK)[1]


def test_subject_is_one_line() -> None:
    assert "\n" not in compose("FUNDED", "uno\r\ndos", Mxn(100), LINK)[0]


def two_accounts(env: Env) -> tuple[str, str]:
    return verified_account(env, ANA, PW), verified_account(env, BETO, PW)


def open_deal(env: Env, seller: str, buyer: str) -> dict[str, Any]:
    made = call(env, "POST", "/deals", {"title": "Guitarra", "amount": "50.00"}, session=seller)
    deal_id = made["dealId"]
    env.drain(deal_id)  # production order: the outbox runs right after the create, before anyone joins
    joined = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]}, session=buyer)
    return {"id": deal_id, "invite": made["invite"], "seller": made["sellerToken"], "buyer": joined["buyerToken"]}


def run_to_funded(env: Env, d: dict[str, Any]) -> str:
    deal_id = d["id"]
    h = call(env, "GET", f"/deals/{deal_id}")["termsHash"]
    for t in (d["seller"], d["buyer"]):
        assert call(env, "POST", f"/deals/{deal_id}/sign", {"termsHash": h}, t)["http"] == 200
    env.drain(deal_id)
    qr = call(env, "GET", f"/deals/{deal_id}", token=d["buyer"])["charge"]["qrId"]
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["http"] == 200
    env.drain(deal_id)
    return qr


def test_two_email_accounts_get_the_right_mails_through_release(env: Env) -> None:
    seller, buyer = two_accounts(env)
    mailer().sent.clear()
    d = open_deal(env, seller, buyer)
    deal_id = d["id"]
    env.drain(deal_id)
    run_to_funded(env, d)
    pass_token = call(env, "POST", f"/deals/{deal_id}/handover-pass", {}, d["buyer"])["pass"]
    assert call(env, "POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, d["seller"])["http"] == 200
    env.drain(deal_id)

    sent = [(m.to, m.subject) for m in mailer().sent]
    assert not any(s.startswith("Te proponen un trato") for _, s in sent)  # no buyer account exists yet
    assert sorted(to for to, s in sent if s.startswith("Tu dinero está guardado")) == [ANA, BETO]
    assert sorted(to for to, s in sent if s.startswith("¡Trato hecho!")) == [ANA, BETO]
    assert any(to == BETO and s.startswith("Ya hay QR") for to, s in sent)
    secrets = [d["seller"], d["buyer"], d["invite"], pass_token]
    for m in mailer().sent:
        assert f"/#/trato/{deal_id}" in m.body and m.code == ""
        for s in secrets:
            assert s not in m.body and s not in m.subject
        other = ANA if m.to == BETO else BETO
        assert other not in m.body and other not in m.subject


def test_cancel_mails_only_the_other_party(env: Env) -> None:
    seller, buyer = two_accounts(env)
    d = open_deal(env, seller, buyer)
    env.drain(d["id"])
    mailer().sent.clear()
    assert call(env, "POST", f"/deals/{d['id']}/cancel", {}, d["seller"])["http"] == 200
    env.drain(d["id"])
    assert [(m.to, m.subject) for m in mailer().sent] == [(BETO, "El trato se canceló: Guitarra")]


def test_buyer_without_an_account_gets_nothing(env: Env) -> None:
    seller = verified_account(env, ANA, PW)
    made = call(env, "POST", "/deals", {"title": "Guitarra", "amount": "50.00"}, session=seller)
    call(env, "POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]})
    mailer().sent.clear()
    assert call(env, "POST", f"/deals/{made['dealId']}/cancel", {}, made["sellerToken"])["http"] == 200
    env.drain(made["dealId"])
    assert mailer().sent == []


def test_passkey_only_account_gets_nothing(env: Env) -> None:
    seller = verified_account(env, ANA, PW)
    phone = str(sign_up(env, Authenticator(), "Beto")["session"])
    d = open_deal(env, seller, phone)
    mailer().sent.clear()
    assert call(env, "POST", f"/deals/{d['id']}/cancel", {}, d["seller"])["http"] == 200
    env.drain(d["id"])
    assert mailer().sent == []


def test_a_mailer_that_raises_does_not_stop_the_deal_or_other_effects(
    env: Env, capsys: pytest.CaptureFixture[str]
) -> None:
    seller, buyer = two_accounts(env)
    d = open_deal(env, seller, buyer)

    def boom(_: object) -> None:
        raise RuntimeError(f"smtp down for {BETO}")

    mailer().on_send = boom
    env.drain(d["id"])
    h = call(env, "GET", f"/deals/{d['id']}")["termsHash"]
    for t in (d["seller"], d["buyer"]):
        assert call(env, "POST", f"/deals/{d['id']}/sign", {"termsHash": h}, t)["http"] == 200
    env.drain(d["id"])  # drain asserts no batch failure: the failed mails did not stop the outbox
    view = call(env, "GET", f"/deals/{d['id']}", token=d["buyer"])
    assert view["charge"]["qrId"] and any(t == "FUNDING" for _, _, t in env.scheduler.scheduled.values())
    err = capsys.readouterr().err
    assert "notice not sent" in err and BETO not in err and "Guitarra" not in err
