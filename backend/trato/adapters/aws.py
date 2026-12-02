"""AWS adapters that are not the store: simulated payout (model C), EventBridge Scheduler, secrets."""

from __future__ import annotations

import contextlib
import json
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
        at = datetime.fromtimestamp(at_ms / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S")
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


@cache
def secret_json(arn: str) -> dict[str, str]:
    raw: str = boto3.client("secretsmanager").get_secret_value(SecretId=arn)["SecretString"]
    parsed: dict[str, str] = json.loads(raw)
    return parsed
