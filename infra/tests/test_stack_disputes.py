"""The mediator routes, the allowlist variable and the `disputes` flag of config.json."""

import json
from pathlib import Path

import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack

A, B = "A" * 22, "b_-" + "c" * 19
X, Y, Z = (
    "kOnNkYkZi8NrOebO8L7O7-_Kzmo-Jjy9demkecl_QT0",
    "F5Nd2Ayc9kdpBzPDCdbxLQT4HLh2zLk0m3-1s7lXlDc",
    "53QHSx5Ekt5xYswp4yWYaogtiNeowf_iKlDxavrIf8g",
)  # real SHA-256 fingerprints


def synth(**context: object) -> Template:
    return Template.from_stack(TratoSeguroStack(App(context=context), "T"))


def config_json(tmp_path: Path, **context: str) -> dict[str, object]:
    app = App(context=context, outdir=str(tmp_path))
    TratoSeguroStack(app, "T")
    app.synth()
    (found,) = tmp_path.glob("asset.*/config.json")
    return json.loads(found.read_text())


def api_function(t: Template) -> tuple[str, dict[str, str]]:
    (found,) = [
        (name, f["Properties"]["Environment"]["Variables"])
        for name, f in t.find_resources("AWS::Lambda::Function").items()
        if f["Properties"]["Handler"] == "trato.handlers.api.handler"
    ]
    return found


def test_get_and_post_mediation_proxy_to_the_api_lambda() -> None:
    t = synth()
    name, _ = api_function(t)
    integrations = t.find_resources("AWS::ApiGatewayV2::Integration")
    routes = {
        r["Properties"]["RouteKey"]: r["Properties"] for r in t.find_resources("AWS::ApiGatewayV2::Route").values()
    }
    for key in ("GET /mediation/{proxy+}", "POST /mediation/{proxy+}"):
        integration = integrations[routes[key]["Target"]["Fn::Join"][1][1]["Ref"]]["Properties"]
        assert integration["IntegrationType"] == "AWS_PROXY" and integration["IntegrationUri"]["Fn::GetAtt"][0] == name


def test_the_context_reaches_the_api_lambda_and_only_it() -> None:
    t = synth(mediators=f"{B}:{Y}, {A}:{X},{A}:{Z}")
    _, env = api_function(t)
    assert env["MEDIATOR_ACCOUNT_IDS"] == ",".join([f"{A}:{Z}", f"{A}:{X}", f"{B}:{Y}"])
    others = [
        f["Properties"]["Environment"]["Variables"]
        for f in t.find_resources("AWS::Lambda::Function").values()
        if f["Properties"]["Handler"] != "trato.handlers.api.handler"
    ]
    assert others
    assert all("MEDIATOR_ACCOUNT_IDS" not in v for v in others)


def test_no_mediators_leaves_the_variable_empty() -> None:
    assert api_function(synth())[1]["MEDIATOR_ACCOUNT_IDS"] == ""
    assert api_function(synth(mediators=""))[1]["MEDIATOR_ACCOUNT_IDS"] == ""


def test_config_json_says_whether_disputes_are_on(tmp_path: Path) -> None:
    assert config_json(tmp_path / "off")["disputes"] is False
    assert config_json(tmp_path / "empty", mediators="")["disputes"] is False
    assert config_json(tmp_path / "on", mediators=f"{A}:{X}")["disputes"] is True


@pytest.mark.parametrize(
    "bad",
    [
        "nope",
        f"{A}",
        f"{A}:",
        f"{A}:{X},nope",
        f"{A}:{X},",
        f"{A}:short",
        f"{A}:{X}+",
        f"{A}:{X}x",
        f"{A}:{X[:42]}",
        f"{A}x:{X}",
        7,
        False,
    ],
)
def test_a_bad_id_fails_synth_and_names_the_fix(bad: object) -> None:
    with pytest.raises(ValueError, match=r"-c mediators="):
        synth(mediators=bad)
