from typing import Any

from bounty_audit import audit


def tpl(*resources: tuple[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {"t.json": {"Resources": {f"R{i}": {"Type": t, "Properties": p} for i, (t, p) in enumerate(resources)}}}


OK: list[tuple[str, dict[str, Any]]] = [
    ("AWS::Lambda::Function", {"Runtime": "python3.13"}),
    ("AWS::ApiGatewayV2::Api", {}),
    ("AWS::ApiGatewayV2::Integration", {"IntegrationType": "AWS_PROXY"}),
    ("AWS::DynamoDB::Table", {}),
]


def test_compliant_template_passes() -> None:
    assert audit(tpl(*OK))[0] == []


def test_node_lambda_fails_with_the_fix() -> None:
    [e] = audit(tpl(*OK, ("AWS::Lambda::Function", {"Runtime": "nodejs22.x"})))[0]
    assert "PYTHON_3_13" in e and "auto_delete_objects" in e


def test_other_stores_and_missing_pieces_fail() -> None:
    errors = audit(tpl(("AWS::RDS::DBInstance", {}), ("AWS::Lambda::Function", {"Runtime": "python3.13"})))[0]
    assert any("relational" in e for e in errors)
    assert any("No API Gateway" in e for e in errors)
    assert any("No DynamoDB" in e for e in errors)
