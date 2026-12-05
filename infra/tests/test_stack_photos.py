import json
from collections.abc import Mapping
from typing import Any

from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack


def _template() -> Template:
    return Template.from_stack(TratoSeguroStack(App(), "T"))


def _photos_bucket(t: Template) -> tuple[str, Mapping[str, Any]]:
    found = {k: v for k, v in t.find_resources("AWS::S3::Bucket").items() if k.startswith("Photos")}
    assert len(found) == 1
    return next(iter(found.items()))


def test_the_bucket_is_private_encrypted_and_expires_pending() -> None:
    t = _template()
    _, bucket = _photos_bucket(t)
    props = bucket["Properties"]
    assert all(props["PublicAccessBlockConfiguration"].values()) and len(props["PublicAccessBlockConfiguration"]) == 4
    assert props["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]["ServerSideEncryptionByDefault"]
    rules = props["LifecycleConfiguration"]["Rules"]
    assert [(r["Prefix"], r["ExpirationInDays"], r["Status"]) for r in rules] == [("pending/", 1, "Enabled")]
    policies = [p for k, p in t.find_resources("AWS::S3::BucketPolicy").items() if k.startswith("Photos")]
    assert "aws:SecureTransport" in json.dumps(policies)


def test_only_the_api_lambda_can_read_or_write_it() -> None:
    t = _template()
    logical, _ = _photos_bucket(t)
    roles_with_access: set[str] = set()
    for policy in t.find_resources("AWS::IAM::Policy").values():
        for st in policy["Properties"]["PolicyDocument"]["Statement"]:
            if logical in json.dumps(st.get("Resource")) and any(a.startswith("s3:") for a in _list(st["Action"])):
                roles_with_access.update(r["Ref"] for r in policy["Properties"]["Roles"])
    api_fn = next(v for k, v in t.find_resources("AWS::Lambda::Function").items() if k.startswith("ApiFn"))
    assert roles_with_access == {api_fn["Properties"]["Role"]["Fn::GetAtt"][0]}
    holders = [k for k, v in t.find_resources("AWS::Lambda::Function").items() if "PHOTOS_BUCKET" in json.dumps(v)]
    assert len(holders) == 1 and holders[0].startswith("ApiFn")


def _list(x: object) -> list[str]:
    return [x] if isinstance(x, str) else list(x)  # type: ignore[arg-type]
