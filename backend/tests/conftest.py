"""Slice harness: moto DynamoDB (in-process, no network), FakePey, FakeScheduler, a settable clock.
`env.drain()` stands in for DynamoDB Streams: it feeds unseen OUTBOX# items to the outbox Lambda."""

import base64
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import boto3
import pytest
from boto3.dynamodb.types import TypeSerializer
from hypothesis import settings
from moto import mock_aws

from trato.adapters.aws import SimulatedPayout
from trato.adapters.fakes import FakePey, FakeScheduler
from trato.adapters.store import DealStore
from trato.handlers import api, outbox, pey_webhook, wiring
from trato.handlers.wiring import Deps, default_policy

settings.register_profile("default", max_examples=400, deadline=None)
settings.register_profile("slow", max_examples=5000, deadline=None)  # pnpm check:full
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))

SECRET = "whsec_" + base64.b64encode(b"test-secret-test-secret-32bytes!").decode()
T0 = 1_765_000_000_000


@dataclass
class Env:
    store: DealStore
    pey: FakePey
    scheduler: FakeScheduler
    clock: list[int]
    seen: set[tuple[str, str]] = field(default_factory=set[tuple[str, str]])

    def now_s(self) -> int:
        return self.clock[0] // 1000

    def call(self, method: str, path: str, body: dict[str, Any] | None = None, token: str = "") -> dict[str, Any]:
        event = {
            "requestContext": {"http": {"method": method}},
            "rawPath": path,
            "headers": {"authorization": f"Bearer {token}"} if token else {},
            "body": json.dumps(body or {}),
        }
        r = api.handler(event)
        return {**json.loads(r["body"]), "http": r["statusCode"]}

    def webhook(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        r = pey_webhook.handler({"headers": headers, "body": body.decode(), "isBase64Encoded": False})
        return {**json.loads(r["body"]), "http": r["statusCode"]}

    def drain(self, deal_id: str) -> int:
        ran = 0
        while True:
            fresh = [i for i in self.store.outbox_items(deal_id) if (deal_id, i["sk"]) not in self.seen]
            if not fresh:
                return ran
            for item in fresh:
                self.seen.add((deal_id, item["sk"]))
                ser = TypeSerializer()
                record = {
                    "dynamodb": {"NewImage": {k: ser.serialize(v) for k, v in item.items()}, "SequenceNumber": "1"}
                }
                assert outbox.handler({"Records": [record]}) == {"batchItemFailures": []}
                ran += 1


@pytest.fixture
def env() -> Iterator[Env]:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        db = boto3.client("dynamodb", region_name="us-east-1")
        db.create_table(
            TableName="t",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        clock = [T0]
        e = Env(DealStore("t", db), FakePey(SECRET), FakeScheduler(lambda: clock[0]), clock)
        wiring.use(Deps(e.store, e.pey, SimulatedPayout(), e.scheduler, SECRET, default_policy(), lambda: clock[0]))
        yield e
        wiring.use(None)
