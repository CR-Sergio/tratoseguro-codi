"""The whole in-person journey on the dev server's engine (moto + FakePey), two tokens, no sockets:
create, invite, join, both sign, dev pay, funded, handover pass, seller confirms, settled."""

import json
import os
from collections.abc import Iterator
from typing import Any

import pytest
from dev_server import Dev
from moto import mock_aws


@pytest.fixture
def dev() -> Iterator[Dev]:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        yield Dev()


def call(
    dev: Dev, method: str, path: str, body: dict[str, Any] | None = None, token: str = ""
) -> tuple[int, dict[str, Any]]:
    from trato.handlers import api

    event = {
        "requestContext": {"http": {"method": method}},
        "rawPath": path,
        "headers": {"authorization": f"Bearer {token}"} if token else {},
        "body": json.dumps(body or {}),
    }
    r = api.handler(event)
    parts = path.split("/")
    if len(parts) > 2:
        dev.drain(parts[2])
    return r["statusCode"], json.loads(r["body"])


def test_journey_create_to_released(dev: Dev) -> None:
    status, made = call(dev, "POST", "/deals", {"title": "iPhone 13 usado", "amount": "0.01"})
    assert status == 201
    deal_id, seller = made["dealId"], made["sellerToken"]

    status, joined = call(dev, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})
    assert status == 201
    buyer = joined["buyerToken"]
    again = call(dev, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})
    assert again[0] == 409 and again[1]["error"] == "INVITE_USED"

    _, seen = call(dev, "GET", f"/deals/{deal_id}", token=seller)
    assert seen["you"] == "SELLER" and "charge" not in seen
    terms = seen["termsHash"]
    assert call(dev, "POST", f"/deals/{deal_id}/sign", {"termsHash": terms}, seller)[0] == 200
    assert call(dev, "POST", f"/deals/{deal_id}/sign", {"termsHash": terms}, buyer)[0] == 200

    _, seen = call(dev, "GET", f"/deals/{deal_id}", token=buyer)
    assert seen["status"] == "SIGNED" and seen["charge"]["qrString"].startswith("codi://")
    _, seen = call(dev, "GET", f"/deals/{deal_id}", token=seller)
    assert "charge" not in seen  # only the buyer sees the payment instrument

    assert dev.pay(deal_id)[0] == 200
    _, seen = call(dev, "GET", f"/deals/{deal_id}", token=buyer)
    assert seen["status"] == "FUNDED"

    status, issued = call(dev, "POST", f"/deals/{deal_id}/handover-pass", {}, buyer)
    assert status == 200 and issued["pass"]
    assert call(dev, "POST", f"/deals/{deal_id}/handover", {"pass": "wrong-code"}, token=seller)[0] >= 400

    status, _ = call(dev, "POST", f"/deals/{deal_id}/handover", {"pass": issued["pass"]}, token=seller)
    assert status == 200
    _, final = call(dev, "GET", f"/deals/{deal_id}", token=seller)
    assert final["status"] == "RELEASED"
    assert final["settlement"]["toSeller"] == "0.01"
    assert final["settlement"]["toBuyer"] == "0.00"
