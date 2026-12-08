"""`pnpm dev` serves the cap and the demo flag the way the deployed config.json does, and refuses a bad cap."""

import pytest
from dev_server import Dev
from moto import mock_aws

from trato.domain.money import to_decimal_string
from trato.handlers import wiring


@pytest.fixture(autouse=True)
def _restore_wiring():
    yield
    wiring.use(None)


def test_the_cap_comes_from_max_amount_mxn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_AMOUNT_MXN", "100")
    with mock_aws():
        dev = Dev()
    assert to_decimal_string(dev.max_amount) == "100.00"
    assert wiring.get().policy.max_amount == dev.max_amount


def test_an_unset_cap_is_the_codi_maximum(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAX_AMOUNT_MXN", raising=False)
    with mock_aws():
        assert to_decimal_string(Dev().max_amount) == "8000.00"


def test_a_cap_the_lambda_would_refuse_stops_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAX_AMOUNT_MXN", "0")
    with mock_aws(), pytest.raises(ValueError, match="out of range"):
        Dev()
