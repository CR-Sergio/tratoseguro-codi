"""AWS adapters that are not the store: simulated payout (model C), EventBridge Scheduler, secrets."""

from __future__ import annotations

import base64
import binascii
import contextlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from typing import Any

import boto3

from trato.domain.model import PayoutLeg, TimerKind


class SimulatedPayout:
    """Model C. pey has no payout API and holding third-party funds needs a CNBV licence, so the
    release is recorded, not sent. The payout id is deterministic, so a retry confirms the same leg."""

    def pay(self, deal_id: str, leg: PayoutLeg) -> str:
        return leg.payout_id


class EventBridgeScheduler:
    def __init__(self, group: str, target_arn: str, role_arn: str, client: Any = None) -> None:
        self._group, self._target, self._role = group, target_arn, role_arn
        self._client: Any = client or boto3.client("scheduler")

    def schedule(self, name: str, at_ms: int, deal_id: str, timer: TimerKind) -> None:
        at = datetime.fromtimestamp(-(-at_ms // 1000), tz=UTC).strftime("%Y-%m-%dT%H:%M:%S")
        # Same name already scheduled: idempotent.
        with contextlib.suppress(self._client.exceptions.ConflictException):
            self._client.create_schedule(
                Name=name[:64],
                GroupName=self._group,
                ScheduleExpression=f"at({at})",
                FlexibleTimeWindow={"Mode": "OFF"},
                ActionAfterCompletion="DELETE",
                Target={
                    "Arn": self._target,
                    "RoleArn": self._role,
                    "Input": json.dumps({"dealId": deal_id, "timer": timer}),
                },
            )


class PeySecretMissing(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PeySecret:
    api_key: str
    webhook_secret: str


def _fix(name: str) -> str:
    return (
        f"A human creates it once per AWS account: aws secretsmanager create-secret --name {name} "
        """--secret-string '{"apiKey": "<pey API key>", "webhookSecret": "whsec_..."}'. """
        "Agents never do this: it holds the real pey key."
    )


def parse_pey_secret(name: str, raw: str) -> PeySecret:
    """The secret is created by hand, so its shape is checked here, at the boundary."""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise PeySecretMissing(f"Secret {name} is not JSON. {_fix(name)}") from None
    api_key, hook = (data.get(k) if isinstance(data, dict) else None for k in ("apiKey", "webhookSecret"))
    if not isinstance(api_key, str) or not api_key or not isinstance(hook, str) or not hook.startswith("whsec_"):
        raise PeySecretMissing(f"Secret {name} needs a non-empty apiKey and a whsec_ webhookSecret. {_fix(name)}")
    try:
        key = base64.b64decode(hook.removeprefix("whsec_"))
    except binascii.Error:
        raise PeySecretMissing(f"Secret {name}: webhookSecret key is not valid base64. {_fix(name)}") from None
    if not key:  # an empty HMAC key means anyone can sign
        raise PeySecretMissing(f"Secret {name}: webhookSecret must be whsec_ plus a non-empty key. {_fix(name)}")
    return PeySecret(api_key, hook)


@cache
def load_pey_secret(name: str) -> PeySecret:
    client: Any = boto3.client("secretsmanager")
    try:
        raw: str = client.get_secret_value(SecretId=name)["SecretString"]
    except client.exceptions.ResourceNotFoundException:
        raise PeySecretMissing(f"Secret {name} does not exist. {_fix(name)}") from None
    return parse_pey_secret(name, raw)
