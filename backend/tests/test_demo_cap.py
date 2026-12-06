"""The per-deploy amount cap: configured from MAX_AMOUNT_MXN, refused out of range, frozen into each deal."""

from dataclasses import replace

import pytest
from conftest import Env

from trato.config import parse_max_amount
from trato.domain.money import parse_mxn
from trato.handlers import wiring
from trato.handlers.wiring import default_policy


def test_unset_keeps_the_codi_limit() -> None:
    assert parse_max_amount(None) == parse_mxn("8000.00") == parse_mxn("8000")
    assert parse_max_amount("") == parse_mxn("8000.00")
    assert default_policy().max_amount == parse_mxn("8000.00")


@pytest.mark.parametrize("raw", ["1", "1.00", "100", "99.5", "8000", "8000.00"])
def test_in_range_values_are_accepted(raw: str) -> None:
    assert parse_max_amount(raw) == parse_mxn(raw)


@pytest.mark.parametrize("raw", ["8000.01", "9000", "0.99", "0", "-1", "mil", "1e3"])
def test_out_of_range_or_garbled_values_are_refused_with_the_fix(raw: str) -> None:
    with pytest.raises(ValueError, match=r"maxAmountMxn.*1\.00 to 8000\.00"):
        parse_max_amount(raw)


def test_the_api_enforces_the_configured_cap_and_names_it(env: Env) -> None:
    deps = wiring.get()
    wiring.use(replace(deps, policy=default_policy(max_amount=parse_mxn("100.00"))))
    assert env.call("POST", "/deals", {"title": "bici", "amount": "100.00"})["http"] == 201
    over = env.call("POST", "/deals", {"title": "bici", "amount": "100.01"})
    assert over["http"] == 409 and over["error"] == "AMOUNT_OVER_LIMIT" and over["maxAmount"] == "100.00"


def test_changing_the_cap_never_changes_an_existing_deal(env: Env) -> None:
    deps = wiring.get()
    wiring.use(replace(deps, policy=default_policy(max_amount=parse_mxn("100.00"))))
    deal_id = env.call("POST", "/deals", {"title": "bici", "amount": "50.00"})["dealId"]
    wiring.use(replace(deps, policy=default_policy(max_amount=parse_mxn("8000.00"))))
    loaded = env.store.load(deal_id)
    assert loaded is not None and loaded[0].policy.max_amount == parse_mxn("100.00")


def _load_from_environment(monkeypatch: pytest.MonkeyPatch, cap: str) -> None:
    from types import SimpleNamespace

    monkeypatch.setenv("MAX_AMOUNT_MXN", cap)
    monkeypatch.setenv("TABLE_NAME", "t")
    monkeypatch.setenv("PEY_SECRET_NAME", "x")
    monkeypatch.setenv("SCHEDULE_GROUP", "g")
    monkeypatch.setenv("PHOTOS_BUCKET", "b")
    monkeypatch.setattr(
        "trato.adapters.aws.load_pey_secret", lambda _name: SimpleNamespace(api_key="k", webhook_secret="whsec_x")
    )
    wiring.use(None)


def test_a_running_lambda_turns_the_environment_variable_into_its_policy(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_from_environment(monkeypatch, "100")
    assert env.call("POST", "/deals", {"title": "bici", "amount": "100.00"})["http"] == 201
    over = env.call("POST", "/deals", {"title": "bici", "amount": "100.01"})
    assert over["http"] == 409 and over["error"] == "AMOUNT_OVER_LIMIT" and over["maxAmount"] == "100.00"


def test_a_bad_environment_value_fails_at_load(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    _load_from_environment(monkeypatch, "9000")
    with pytest.raises(ValueError, match="maxAmountMxn"):
        wiring.get()


def test_an_amount_of_zero_or_less_is_a_bad_request_not_a_limit_error(env: Env) -> None:
    for amount in ("0", "0.00", "-5"):
        r = env.call("POST", "/deals", {"title": "bici", "amount": amount})
        assert r["http"] == 400 and r["error"] == "AMOUNT_INVALID", (amount, r)
