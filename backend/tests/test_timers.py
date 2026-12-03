"""ScheduleTimer through the outbox. EventBridge Scheduler rejects at() in the past (FakeScheduler does
too), so a timer whose deadline already passed fires inline instead of failing the batch forever."""

from conftest import Env
from test_slice import open_deal

from trato.handlers.outbox import SCHEDULER_LEAD_MS
from trato.handlers.wiring import default_policy


def signed_not_drained(env: Env) -> str:
    deal_id, seller, buyer = open_deal(env)
    h = env.call("GET", f"/deals/{deal_id}")["termsHash"]
    env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, seller)
    assert env.call("POST", f"/deals/{deal_id}/sign", {"termsHash": h}, buyer)["state"] == "AwaitingFunds"
    return deal_id


def test_a_timer_already_due_fires_inline(env: Env) -> None:
    deal_id = signed_not_drained(env)
    env.clock[0] += default_policy().funding_ttl_ms + 1  # the outbox runs after the funding deadline
    env.drain(deal_id)  # asserts no batchItemFailures
    assert env.call("GET", f"/deals/{deal_id}")["state"] == "Expired"
    assert not any(t == "FUNDING" for _, _, t in env.scheduler.scheduled.values())


def test_a_timer_due_in_milliseconds_is_scheduled_a_lead_ahead(env: Env) -> None:
    deal_id = signed_not_drained(env)
    env.clock[0] += default_policy().funding_ttl_ms - 10
    env.drain(deal_id)
    [at] = [at for at, _, t in env.scheduler.scheduled.values() if t == "FUNDING"]
    assert at == env.clock[0] + SCHEDULER_LEAD_MS


def test_a_future_timer_is_scheduled_at_its_deadline(env: Env) -> None:
    deal_id = signed_not_drained(env)
    env.drain(deal_id)
    [at] = [at for at, _, t in env.scheduler.scheduled.values() if t == "FUNDING"]
    assert at == env.clock[0] + default_policy().funding_ttl_ms
