"""The ops report reads a moto table and never writes to it."""

from dataclasses import replace
from typing import Any
from unittest.mock import patch

from conftest import Env
from test_slice import sign_both

from trato import ops
from trato.domain import ledger
from trato.domain.model import Changed


def run(env: Env, *argv: str) -> list[str]:
    lines: list[str] = []
    assert ops.main(list(argv), env.store, lines.append) == 0
    return lines


def snapshot(env: Env) -> list[dict[str, Any]]:
    return sorted(env.store.db.scan(TableName=env.store.table)["Items"], key=lambda i: (i["pk"]["S"], i["sk"]["S"]))


def test_report_shows_state_balances_late_funds_and_unmatched(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    env.webhook(*env.pey.pay(qr, env.now_s()))
    headers, body = env.pey.pay(qr, env.now_s())
    assert env.webhook(headers, body)["result"] == "LateFundsRecorded"
    env.store.record_unmatched("tx-orphan", "UNKNOWN_QR", '{"amount": "10.00"}')

    out = run(env, deal_id)
    text = "\n".join(out)
    assert f"deal {deal_id}  state=FundedInPerson" in text
    assert f"ledger {ledger.hold(deal_id)} = " in text
    assert "late funds: 0.01" in text
    assert "UNMATCHED payments: 1" in text and "UNMATCHED#tx-orphan  reason=UNKNOWN_QR" in text


def test_all_lists_every_deal_and_a_deal_without_late_funds_says_none(env: Env) -> None:
    first, _, _ = sign_both(env)
    second = env.call("POST", "/deals", {"title": "otra", "amount": "10.00"})["dealId"]
    text = "\n".join(run(env, "--all"))
    assert f"deal {first}" in text and f"deal {second}" in text
    assert "late funds: none" in text
    assert "UNMATCHED payments: 0" in text


def test_unknown_deal_is_reported_not_raised(env: Env) -> None:
    assert "not found" in "\n".join(run(env, "0" * 32))


def test_it_never_writes(env: Env) -> None:
    deal_id, _, _ = sign_both(env)
    env.store.record_unmatched("k", "UNKNOWN_QR", "{}")
    before = snapshot(env)
    run(env, "--all")
    run(env, deal_id)
    assert snapshot(env) == before
    with (
        patch.object(env.store.db, "put_item", side_effect=AssertionError("write")),
        patch.object(env.store.db, "update_item", side_effect=AssertionError("write")),
        patch.object(env.store.db, "transact_write_items", side_effect=AssertionError("write")),
        patch.object(env.store.db, "delete_item", side_effect=AssertionError("write")),
    ):
        run(env, "--all")


def test_usage_and_missing_table(monkeypatch: Any) -> None:
    lines: list[str] = []
    assert ops.main([], None, lines.append) == 2
    monkeypatch.delenv("TABLE_NAME", raising=False)
    assert ops.main(["--all"], None, lines.append) == 2
    assert any("TABLE_NAME" in line for line in lines)


def _put(env: Env, pk: str, sk: str, **extra: Any) -> None:
    from boto3.dynamodb.types import TypeSerializer

    ser = TypeSerializer()
    item = {"pk": pk, "sk": sk, **extra}
    env.store.db.put_item(TableName=env.store.table, Item={k: ser.serialize(v) for k, v in item.items()})


def test_all_reads_only_deal_rows_not_accounts_emails_sessions_or_devices(env: Env) -> None:
    deal_id, _, _ = sign_both(env)
    _put(env, "ACCOUNT#acc-secret-1", "META", name="x")
    _put(env, "EMAIL#someone@example.com", "META", account="acc-secret-1")
    _put(env, "SESSION#sess-secret-2", "META", account="acc-secret-1")
    _put(env, "DEVICE#dev-secret-3", "META", account="acc-secret-1")
    text = "\n".join(run(env, "--all"))
    assert f"deal {deal_id}" in text
    for leaked in ("acc-secret-1", "someone@example.com", "sess-secret-2", "dev-secret-3", "not found"):
        assert leaked not in text


def test_all_reports_a_malformed_deal_row_and_goes_on(env: Env) -> None:
    good, _, _ = sign_both(env)
    _put(env, "DEAL#broken-1", "META", data="{not json", version=1, tokens={})
    text = "\n".join(run(env, "--all"))
    assert "deal broken-1  unreadable" in text
    assert f"deal {good}  state=" in text
    assert "UNMATCHED payments: 0" in text


def test_late_funds_without_a_refund_leg_are_not_called_returning(env: Env) -> None:
    deal_id, _, buyer = sign_both(env)
    qr = env.call("GET", f"/deals/{deal_id}", token=buyer)["charge"]["qrId"]
    env.webhook(*env.pey.pay(qr, env.now_s()))
    assert env.webhook(*env.pey.pay(qr, env.now_s()))["result"] == "LateFundsRecorded"
    loaded = env.store.load(deal_id)
    assert loaded is not None
    deal = loaded[0]
    assert getattr(deal.state, "refunding", ())
    text = "\n".join(run(env, deal_id))
    assert "0.01 returning" in text and "not scheduled" not in text

    legacy = Changed(replace(deal.state, refunding=()), "Legacy", ())
    env.store.commit(deal, legacy, "test", "SYSTEM", env.now_s() * 1000, ())
    text = "\n".join(run(env, deal_id))
    assert "0.00 returning" in text
    assert "0.01 not scheduled: settle by hand" in text
