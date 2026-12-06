"""The pey secret is created by a human. A missing or malformed one fails at cold start with the fix."""

import json
import os

import boto3
import pytest
from moto import mock_aws

from trato.adapters.aws import PeySecret, PeySecretMissing, load_pey_secret, parse_pey_secret

NAME = "tratoseguro/pey"


GOOD_KEY = "whsec_YWJjZA=="  # base64 of "abcd"


def test_a_good_secret_parses() -> None:
    raw = json.dumps({"apiKey": "pk_live_x", "webhookSecret": GOOD_KEY})
    assert parse_pey_secret(NAME, raw) == PeySecret("pk_live_x", GOOD_KEY)


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        json.dumps({"apiKey": "pk"}),
        json.dumps({"apiKey": "pk", "webhookSecret": "plain"}),
        json.dumps({"apiKey": "pk", "webhookSecret": "whsec_abc"}),  # not valid base64: refused at load
    ],
)
def test_a_malformed_secret_names_the_fix(raw: str) -> None:
    with pytest.raises(PeySecretMissing, match="create-secret --name tratoseguro/pey"):
        parse_pey_secret(NAME, raw)


def test_a_missing_secret_names_the_fix() -> None:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    load_pey_secret.cache_clear()
    with mock_aws():
        with pytest.raises(PeySecretMissing, match=r"does not exist.*create-secret"):
            load_pey_secret(NAME)
        boto3.client("secretsmanager").create_secret(
            Name=NAME, SecretString=json.dumps({"apiKey": "pk", "webhookSecret": GOOD_KEY})
        )
        assert load_pey_secret(NAME).webhook_secret == GOOD_KEY
    load_pey_secret.cache_clear()
