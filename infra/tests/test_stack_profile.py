import json
from pathlib import Path

import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack
from trato.config import PRIVACY_VERSION


def config_json(tmp_path: Path, **context: str) -> dict[str, object]:
    app = App(context=context, outdir=str(tmp_path))
    TratoSeguroStack(app, "T")
    app.synth()
    (found,) = [p for p in tmp_path.glob("asset.*/config.json")]
    return json.loads(found.read_text())


def test_the_contact_email_is_optional_and_public(tmp_path: Path) -> None:
    assert "contactEmail" not in config_json(tmp_path / "off")
    assert config_json(tmp_path / "on", contactEmail="datos@example.com")["contactEmail"] == "datos@example.com"


def test_a_bad_contact_email_stops_the_synth() -> None:
    with pytest.raises(ValueError, match="contactEmail"):
        Template.from_stack(TratoSeguroStack(App(context={"contactEmail": "not an email"}), "T"))


def test_the_contact_email_is_not_in_any_lambda_environment() -> None:
    t = Template.from_stack(TratoSeguroStack(App(context={"contactEmail": "datos@example.com"}), "T"))
    envs = [f["Properties"].get("Environment", {}) for f in t.find_resources("AWS::Lambda::Function").values()]
    assert "datos@example.com" not in json.dumps(envs)


def test_config_json_carries_the_privacy_version_the_backend_checks(tmp_path: Path) -> None:
    assert config_json(tmp_path)["privacyVersion"] == PRIVACY_VERSION


def test_the_profile_routes_reach_the_api_lambda() -> None:
    t = Template.from_stack(TratoSeguroStack(App(), "T"))
    keys = {r["Properties"]["RouteKey"] for r in t.find_resources("AWS::ApiGatewayV2::Route").values()}
    assert {"PATCH /me/{proxy+}", "PUT /me/{proxy+}", "DELETE /me/{proxy+}"} <= keys
    (api,) = t.find_resources("AWS::ApiGatewayV2::Api").values()
    assert {"PATCH", "PUT", "DELETE"} <= set(api["Properties"]["CorsConfiguration"]["AllowMethods"])
