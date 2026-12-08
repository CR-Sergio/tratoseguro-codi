"""B-7: the scheduler must never fire before the deadline (round the at() time up to the next whole second)."""

from datetime import UTC, datetime
from typing import Any

import pytest

from trato.adapters.aws import EventBridgeScheduler


class Stub:
    class exceptions:  # noqa: N801
        ConflictException = KeyError

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def create_schedule(self, **kw: Any) -> None:
        self.calls.append(kw)


BASE = 1_800_000_000_000


@pytest.mark.parametrize("extra", [0, 1, 300, 700, 999])
def test_at_time_is_never_before_the_deadline_and_less_than_a_second_after(extra: int) -> None:
    deadline = BASE + extra
    stub = Stub()
    EventBridgeScheduler("g", "arn:t", "arn:r", client=stub).schedule("n", deadline, "d", "DISPUTE")
    expr = stub.calls[0]["ScheduleExpression"]
    fires = int(datetime.strptime(expr, "at(%Y-%m-%dT%H:%M:%S)").replace(tzinfo=UTC).timestamp() * 1000)
    assert deadline <= fires < deadline + 1000
