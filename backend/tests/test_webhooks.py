import base64

import pytest

from trato.adapters.webhooks import WebhookError, sign, verify

SECRET = "whsec_" + base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
BODY = b'{"type":"codi.qr.payment_received"}'
NOW = 1_765_000_000


def headers(secret: str = SECRET, ts: int = NOW, body: bytes = BODY) -> dict[str, str]:
    return {"webhook-id": "msg_1", "webhook-timestamp": str(ts), "webhook-signature": sign(secret, "msg_1", ts, body)}


def test_known_standard_webhooks_vector() -> None:
    # Vector from the Standard Webhooks reference implementation test suite.
    secret = "whsec_MfKQ9r8GKYqrTwjUPD8ILPZIo2LaLaSw"
    msg_id, ts, payload = "msg_p5jXN8AQM9LWM0D4loKWxJek", 1614265330, b'{"test": 2432232314}'
    expected = "v1,g0hM9SsE+OTPJTGt/tmIKtSyZlE3uFJELVlNIOLJ1OE="
    assert sign(secret, msg_id, ts, payload) == expected


def test_valid_signature_passes_case_insensitive_headers() -> None:
    h = {k.title(): v for k, v in headers().items()}
    assert verify(SECRET, h, BODY, NOW + 10).webhook_id == "msg_1"


def test_any_of_several_signatures_may_match() -> None:
    h = headers()
    h["webhook-signature"] = "v1,AAAA " + h["webhook-signature"]
    assert verify(SECRET, h, BODY, NOW).body == BODY


@pytest.mark.parametrize(
    ("h", "body", "now", "why"),
    [
        (headers(), BODY + b" ", NOW, "no v1 signature"),
        (headers(secret="whsec_" + base64.b64encode(b"other").decode()), BODY, NOW, "no v1 signature"),
        (headers(), BODY, NOW + 301, "tolerance"),
        ({"webhook-id": "x"}, BODY, NOW, "missing"),
    ],
)
def test_rejections(h: dict[str, str], body: bytes, now: int, why: str) -> None:
    with pytest.raises(WebhookError, match=why):
        verify(SECRET, h, body, now)
