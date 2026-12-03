"""The whole in-person journey on the dev server's `Dev` (moto + FakePey), two tokens, dev pay.
Same calls the PWA makes, in the same order; the dev server's outbox drain stands in for Streams."""

import json
import os
from collections.abc import Iterator
from typing import Any

import pytest
from dev_server import Dev
from moto import mock_aws

from trato.handlers import api


@pytest.fixture
def dev() -> Iterator[Dev]:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        yield Dev()


def call(dev: Dev, method: str, path: str, body: dict[str, Any] | None = None, token: str = "") -> dict[str, Any]:
    event = {
        "requestContext": {"http": {"method": method}},
        "rawPath": path,
        "headers": {"authorization": f"Bearer {token}"} if token else {},
        "body": json.dumps(body or {}),
    }
    r = api.handler(event)
    out = json.loads(r["body"])
    parts = path.split("/")
    deal_id = out.get("dealId") or (parts[2] if len(parts) > 2 else "")
    if deal_id:
        dev.drain(str(deal_id))
    return {**out, "http": r["statusCode"]}


def test_seller_and_buyer_walk_create_to_released(dev: Dev) -> None:
    made = call(dev, "POST", "/deals", {"title": "Bici rodada 29", "amount": "4300"})
    assert made["http"] == 201 and made["status"] == "PROPOSED"
    deal_id, seller = made["dealId"], made["sellerToken"]

    joined = call(dev, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})
    assert joined["http"] == 201 and joined["you"] == "BUYER"
    buyer = joined["buyerToken"]
    again = call(dev, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})
    assert again["http"] == 409 and again["error"] == "INVITE_USED"

    terms = call(dev, "GET", f"/deals/{deal_id}", token=buyer)["termsHash"]
    for token in (seller, buyer):
        assert call(dev, "POST", f"/deals/{deal_id}/sign", {"termsHash": terms}, token)["http"] == 200

    awaiting = call(dev, "GET", f"/deals/{deal_id}", token=buyer)
    assert awaiting["state"] == "AwaitingFunds" and awaiting["charge"]["qrString"]
    assert "charge" not in call(dev, "GET", f"/deals/{deal_id}", token=seller)

    status, _ = dev.pay(deal_id)
    assert status == 200
    funded = call(dev, "GET", f"/deals/{deal_id}", token=seller)
    assert funded["status"] == "FUNDED" and funded["passIssued"] is False

    wrong = call(dev, "POST", f"/deals/{deal_id}/handover", {"pass": "nope"}, seller)
    assert wrong["http"] == 409
    pass_token = call(dev, "POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    assert call(dev, "GET", f"/deals/{deal_id}", token=seller)["passIssued"] is True
    done = call(dev, "POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, seller)
    assert done["http"] == 200

    final = call(dev, "GET", f"/deals/{deal_id}", token=buyer)
    assert final["status"] == "RELEASED"
    assert final["settlement"]["toSeller"] == "4300.00" and final["settlement"]["toBuyer"] == "0.00"
