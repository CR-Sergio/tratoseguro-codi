"""The harness's `env.drain` stands in for DynamoDB Streams, which deliver every deal's outbox items.
Outbox sort keys repeat across deals, so drain must track what it ran per deal, not per sort key."""

from conftest import Env
from test_timers import signed_not_drained


def test_drain_runs_the_outbox_of_every_deal_in_a_test(env: Env) -> None:
    first = signed_not_drained(env)
    second = signed_not_drained(env)
    ran_first = env.drain(first)
    assert ran_first > 0
    assert env.drain(second) == ran_first
