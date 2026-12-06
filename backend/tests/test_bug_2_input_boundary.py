"""B-2: hostile or malformed input is refused with a clean 4xx at the boundary; it never crashes (500)."""

import base64
import json
from decimal import Decimal
from typing import Any

import pytest
from conftest import SECRET, Env

from trato.adapters.aws import PeySecretMissing, parse_pey_secret
from trato.adapters.store import VersionConflict
from trato.adapters.webauthn import WebAuthnError, _client_data
from trato.adapters.webhooks import WebhookError, sign, verify
from trato.domain.money import MoneyError, mxn_from_decimal
from trato.handlers import api, pey_webhook

HUGE = "9" * 5000


def send(method: str, path: str, body: str, headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    event = {
        "requestContext": {"http": {"method": method, "sourceIp": "7.7.7.7"}},
        "rawPath": path,
        "headers": headers or {},
        "body": body,
    }
    r = api.handler(event)  # an exception here is a 500 from API Gateway: the test fails
    return r["statusCode"], json.loads(r["body"])


def jpeg_b64(n: int) -> str:
    return base64.b64encode(b"\xff\xd8\xff\xe0" + bytes([n]) * 40).decode()


# 1. a huge integer literal
@pytest.mark.parametrize("path", ["/deals", "/photos", "/auth/email/login", "/me/deals/claim"])
def test_huge_integer_body_is_a_400(env: Env, path: str) -> None:
    status, _ = send("POST", path, '{"amount": ' + HUGE + "}")
    assert status == 400


def test_huge_integer_in_client_data_json_is_a_webauthn_error() -> None:
    with pytest.raises(WebAuthnError):
        _client_data(('{"type": ' + HUGE + "}").encode(), "webauthn.get", b"c", "https://x")


# 2. a lone surrogate
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/auth/register/options", {"displayName": "\ud800"}),
        ("/auth/email/register", {"email": "a@example.com", "password": "\ud800" + "x" * 12, "displayName": "Ana"}),
        ("/auth/email/register", {"email": "a@example.com", "password": "x" * 12, "displayName": "A\udfffb"}),
        ("/auth/email/login", {"email": "\ud800@example.com", "password": "x" * 12}),
        ("/auth/password/forgot", {"email": "\ud800@example.com"}),
        ("/auth/password/reset", {"email": "a@example.com", "code": "123456", "password": "\ud800" + "x" * 12}),
    ],
)
def test_lone_surrogate_is_a_4xx(env: Env, path: str, body: dict[str, Any]) -> None:
    status, _ = send("POST", path, json.dumps(body))
    assert 400 <= status < 500


def test_lone_surrogate_invite_is_a_4xx(env: Env) -> None:
    made = env.call("POST", "/deals", {"title": "Bici", "amount": "100.00"})
    status, _ = send("POST", f"/deals/{made['dealId']}/join", json.dumps({"invite": "\ud800"}))
    assert 400 <= status < 500


# 3. a version race that outlasts the retries
def test_lost_version_race_is_a_409(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    made = env.call("POST", "/deals", {"title": "Bici", "amount": "100.00"})

    def lose(*_a: object, **_k: object) -> None:
        raise VersionConflict("race")

    monkeypatch.setattr(env.store, "commit", lose)
    r = env.call("POST", f"/deals/{made['dealId']}/sign", {"termsHash": made["termsHash"]}, token=made["sellerToken"])
    assert r["http"] == 409 and r["error"] == "VERSION_CONFLICT"


# 4. a signed but malformed pey webhook
@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[1, 2]",
        b"\xff\xfe",
        b'{"type": "codi.qr.payment_received", "transactionId": "t", "amount": 1}',
        b'{"type": "codi.qr.payment_received", "codiQrId": "q", "amount": 1}',
        b'{"type": "codi.qr.payment_received", "codiQrId": "q", "transactionId": "t", "amount": "abc"}',
    ],
)
def test_malformed_signed_webhook_is_a_400(env: Env, body: bytes) -> None:
    r = pey_webhook.handler(
        {
            "headers": {
                "webhook-id": "msg_1",
                "webhook-timestamp": str(env.now_s()),
                "webhook-signature": sign(SECRET, "msg_1", env.now_s(), body),
            },
            "body": base64.b64encode(body).decode(),
            "isBase64Encoded": True,
        }
    )
    assert r["statusCode"] == 400


# 5. the pey secret
@pytest.mark.parametrize("hook", ["whsec_", "whsec_!!!!"])
def test_an_empty_webhook_key_is_refused(hook: str) -> None:
    with pytest.raises(PeySecretMissing):
        parse_pey_secret("n", json.dumps({"apiKey": "pk", "webhookSecret": hook}))


def test_a_webhook_secret_with_bad_base64_is_a_401_not_a_crash() -> None:
    with pytest.raises(WebhookError):
        verify("whsec_abc", {"webhook-id": "m", "webhook-timestamp": "1", "webhook-signature": "v1,x"}, b"{}", 1)


# 6. money never rounds silently
def test_more_than_28_significant_digits_is_refused() -> None:
    with pytest.raises(MoneyError):
        mxn_from_decimal(Decimal("1" + "0" * 30 + ".00"))


# 7. the title
@pytest.mark.parametrize("title", ["", "   ", None, {"a": 1}, ["x"], True, 5, "x" * 500])
def test_title_must_be_a_sane_string(env: Env, title: object) -> None:
    r = env.call("POST", "/deals", {"title": title, "amount": "100.00"})
    assert r["http"] == 400


def test_title_is_trimmed(env: Env) -> None:
    r = env.call("POST", "/deals", {"title": "  Bici  ", "amount": "100.00"})
    assert r["http"] == 201 and r["title"] == "Bici"


# 8. photos the seller never uploaded
def test_photos_seen_in_another_deal_cannot_be_sealed(env: Env) -> None:
    status, up = send("POST", "/photos", json.dumps({"data": jpeg_b64(1)}))
    assert status == 201
    first = env.call("POST", "/deals", {"title": "iPhone", "amount": "5000.00", "photos": [up["sha256"]]})
    assert first["http"] == 201
    joined = env.call("POST", f"/deals/{first['dealId']}/join", {"invite": first["invite"]})
    seen = [p["sha256"] for p in joined["photos"]]
    scam = env.call("POST", "/deals", {"title": "iPhone", "amount": "4000.00", "photos": seen})
    assert scam["http"] == 400 and scam["error"] == "PHOTO_UNKNOWN"
