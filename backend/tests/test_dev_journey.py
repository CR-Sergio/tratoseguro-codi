"""The whole in-person journey on the dev server's `Dev` (moto + FakePey), as two phones would walk it:
seller creates and shares the invite, buyer joins, both sign, the buyer's CoDi QR is paid with the dev
payment, the buyer issues the handover pass, the seller confirms it, and the deal is RELEASED."""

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
    dev.drain(str(out.get("dealId") or path.split("/")[2] if path.count("/") >= 2 else ""))
    return {**out, "http": r["statusCode"]}


def test_two_phones_walk_the_whole_deal_to_released(dev: Dev) -> None:
    made = call(dev, "POST", "/deals", {"title": "Bici de montaña", "amount": "4300"})
    assert made["http"] == 201
    deal, seller = made["dealId"], made["sellerToken"]
    path = f"/deals/{deal}"

    joined = call(dev, "POST", f"{path}/join", {"invite": made["invite"]})
    assert joined["http"] == 201
    buyer = joined["buyerToken"]

    terms = call(dev, "GET", path, token=seller)["termsHash"]
    for token in (seller, buyer):
        assert call(dev, "POST", f"{path}/sign", {"termsHash": terms}, token)["http"] == 200

    buyer_view = call(dev, "GET", path, token=buyer)
    assert buyer_view["state"] == "AwaitingFunds" and buyer_view["charge"]["qrString"]
    assert "charge" not in call(dev, "GET", path, token=seller)  # the QR is the buyer's alone

    status, _ = dev.pay(deal)
    assert status == 200
    funded = call(dev, "GET", path, token=buyer)
    assert funded["status"] == "FUNDED" and funded["state"] == "FundedInPerson"

    pass_token = call(dev, "POST", f"{path}/handover-pass", {}, buyer)["pass"]
    assert call(dev, "GET", path, token=seller)["passIssued"] is True
    assert call(dev, "POST", f"{path}/handover", {"pass": "wrong"}, seller)["http"] == 409
    assert call(dev, "POST", f"{path}/handover", {"pass": pass_token}, seller)["http"] == 200

    final = call(dev, "GET", path, token=seller)
    assert final["status"] == "RELEASED"
    assert final["settlement"]["toSeller"] == "4300.00"
