"""Every Lambda cold-starts with only the environment the stack gives it. The wiring once read PHOTOS_BUCKET, which
only the API holds, so the outbox, webhook and timer Lambdas failed before their first line (no QR, no payment)."""

import json
from collections.abc import Iterator

import boto3
import pytest
from aws_cdk import App
from aws_cdk.assertions import Template
from moto import mock_aws

from stack import TratoSeguroStack
from trato.adapters.aws import load_pey_secret
from trato.handlers import wiring

SECRET = json.dumps({"apiKey": "pk_test_x", "webhookSecret": "whsec_YWJjZA=="})


def _environments() -> dict[str, dict[str, str]]:
    t = Template.from_stack(TratoSeguroStack(App(context={"mediators": ""}), "T"))
    envs: dict[str, dict[str, str]] = {}
    for logical, fn in t.find_resources("AWS::Lambda::Function").items():
        variables = fn["Properties"].get("Environment", {}).get("Variables", {})
        if "TABLE_NAME" in variables:  # an app Lambda, not a CDK helper (bucket deployment, log retention)
            envs[logical] = {k: v if isinstance(v, str) else f"resolved-{k.lower()}" for k, v in variables.items()}
    return envs


ENVIRONMENTS = _environments()


@pytest.fixture
def aws(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-2")
    with mock_aws():
        boto3.client("secretsmanager").create_secret(Name="tratoseguro/pey", SecretString=SECRET)
        load_pey_secret.cache_clear()
        yield
    load_pey_secret.cache_clear()
    wiring.use(None)


def test_the_stack_has_the_four_app_lambdas() -> None:
    names = sorted(k.rstrip("0123456789ABCDEF") for k in ENVIRONMENTS)
    assert names == ["ApiFn", "OutboxFn", "PeyWebhookFn", "TimersFn"]


@pytest.mark.parametrize("logical", sorted(ENVIRONMENTS))
def test_each_lambda_wires_up_with_its_own_environment(
    logical: str, aws: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("PHOTOS_BUCKET", "MAIL_FROM", "MEDIATOR_ACCOUNT_IDS", "WEB_ORIGIN", "MAX_AMOUNT_MXN"):
        monkeypatch.delenv(key, raising=False)
    for key, value in ENVIRONMENTS[logical].items():
        monkeypatch.setenv(key, value)
    wiring.use(None)
    assert wiring.get().store.table == ENVIRONMENTS[logical]["TABLE_NAME"]
