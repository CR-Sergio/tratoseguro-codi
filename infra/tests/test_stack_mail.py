import json

from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack


def test_api_lambda_may_send_mail_from_one_identity_and_nothing_else_does() -> None:
    t = Template.from_stack(TratoSeguroStack(App(context={"mailFrom": "no-reply@trato.example"}), "T"))
    stmts = [
        s
        for p in t.find_resources("AWS::IAM::Policy").values()
        for s in p["Properties"]["PolicyDocument"]["Statement"]
        if "ses:SendEmail" in json.dumps(s["Action"])
    ]
    assert len(stmts) == 1
    resource = json.dumps(stmts[0]["Resource"])
    assert "identity/no-reply@trato.example" in resource and resource.count("identity/") == 1
    fns = [f for f in t.find_resources("AWS::Lambda::Function").values() if "MAIL_FROM" in json.dumps(f)]
    assert len(fns) == 1


def test_without_context_the_placeholder_keeps_synth_offline() -> None:
    t = Template.from_stack(TratoSeguroStack(App(), "T"))
    assert "example.invalid" in json.dumps(t.to_json())
