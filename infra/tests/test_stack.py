import json
import re

import pytest
from aws_cdk import App
from aws_cdk.assertions import Match, Template

from stack import TratoSeguroStack


@pytest.fixture(scope="module")
def template() -> Template:
    return Template.from_stack(TratoSeguroStack(App(), "T"))


def test_every_lambda_is_python(template: Template) -> None:
    for res in template.find_resources("AWS::Lambda::Function").values():
        assert res["Properties"]["Runtime"].startswith("python")


def test_api_routes(template: Template) -> None:
    keys = {r["Properties"]["RouteKey"] for r in template.find_resources("AWS::ApiGatewayV2::Route").values()}
    assert keys == {"POST /deals", "GET /deals/{proxy+}", "POST /deals/{proxy+}", "POST /webhooks/pey"}


def test_ledger_table_is_retained_with_stream_and_pitr(template: Template) -> None:
    template.has_resource(
        "AWS::DynamoDB::Table",
        {
            "DeletionPolicy": "Retain",
            "Properties": Match.object_like(
                {
                    "StreamSpecification": {"StreamViewType": "NEW_IMAGE"},
                    "PointInTimeRecoverySpecification": {"PointInTimeRecoveryEnabled": True},
                    "TimeToLiveSpecification": {"AttributeName": "ttl", "Enabled": True},
                }
            ),
        },
    )


def test_outbox_only_sees_outbox_inserts(template: Template) -> None:
    [esm] = template.find_resources("AWS::Lambda::EventSourceMapping").values()
    [flt] = esm["Properties"]["FilterCriteria"]["Filters"]
    assert json.loads(flt["Pattern"]) == {
        "eventName": ["INSERT"],
        "dynamodb": {"Keys": {"sk": {"S": [{"prefix": "OUTBOX#"}]}}},
    }
    assert esm["Properties"]["FunctionResponseTypes"] == ["ReportBatchItemFailures"]


def test_frontend_bucket_is_private_behind_cloudfront(template: Template) -> None:
    template.has_resource_properties(
        "AWS::S3::Bucket",
        {"PublicAccessBlockConfiguration": Match.object_like({"BlockPublicAcls": True, "RestrictPublicBuckets": True})},
    )
    template.resource_count_is("AWS::CloudFront::OriginAccessControl", 1)


def test_no_secret_value_is_in_the_template(template: Template) -> None:
    """The pey secret is created by a human and referenced by name; CDK never generates or holds a value."""
    text = json.dumps(template.to_json())
    assert not re.search(r"whsec_[A-Za-z0-9+/=]{8,}", text)
    assert "SecretString" not in text and "GenerateSecretString" not in text
    template.resource_count_is("AWS::SecretsManager::Secret", 0)
    for fn in template.find_resources(
        "AWS::Lambda::Function", {"Properties": {"Handler": Match.string_like_regexp("^trato")}}
    ).values():
        assert fn["Properties"]["Environment"]["Variables"]["PEY_SECRET_NAME"] == "tratoseguro/pey"


def test_the_stack_stays_small(template: Template) -> None:
    assert len(template.find_resources("AWS::Lambda::Function")) <= 6  # R6: few moving parts
    template.resource_count_is("AWS::DynamoDB::Table", 1)
    template.resource_count_is("AWS::ApiGatewayV2::Api", 1)
