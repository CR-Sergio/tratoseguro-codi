import json
from pathlib import Path

import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack


def synth(**context: str) -> Template:
    return Template.from_stack(TratoSeguroStack(App(context=context), "T"))


def stage(t: Template) -> dict[str, object]:
    (res,) = t.find_resources("AWS::ApiGatewayV2::Stage").values()
    return res["Properties"]


def test_the_stage_is_throttled_by_default() -> None:
    props = stage(synth())
    assert props["DefaultRouteSettings"] == {"ThrottlingRateLimit": 20, "ThrottlingBurstLimit": 40}


def test_the_webhook_route_has_its_own_larger_bucket() -> None:
    settings = stage(synth())["RouteSettings"]
    assert settings == {"POST /webhooks/pey": {"ThrottlingRateLimit": 100, "ThrottlingBurstLimit": 200}}


def test_limits_come_from_context() -> None:
    props = stage(synth(apiRateLimit="5", apiBurstLimit="10", webhookRateLimit="7", webhookBurstLimit="9"))
    assert props["DefaultRouteSettings"] == {"ThrottlingRateLimit": 5, "ThrottlingBurstLimit": 10}
    assert props["RouteSettings"]["POST /webhooks/pey"] == {"ThrottlingRateLimit": 7, "ThrottlingBurstLimit": 9}  # type: ignore[index]


@pytest.mark.parametrize("bad", ["0", "-3", "fast"])
def test_a_bad_limit_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="apiRateLimit"):
        synth(apiRateLimit=bad)


def env_of(t: Template) -> list[dict[str, str]]:
    return [f["Properties"]["Environment"]["Variables"] for f in t.find_resources("AWS::Lambda::Function").values()]


def test_the_cap_is_unset_by_default_and_set_from_context() -> None:
    assert all("MAX_AMOUNT_MXN" not in v for v in env_of(synth()))
    assert all(v["MAX_AMOUNT_MXN"] == "100" for v in env_of(synth(maxAmountMxn="100")) if "TABLE_NAME" in v)


@pytest.mark.parametrize("bad", ["8000.01", "0.99", "0", "-5", "cien"])
def test_a_cap_out_of_range_is_refused_at_synth(bad: str) -> None:
    with pytest.raises(ValueError, match="maxAmountMxn"):
        synth(maxAmountMxn=bad)


def config_json(tmp_path: Path, **context: str) -> dict[str, object]:
    app = App(context=context, outdir=str(tmp_path))
    TratoSeguroStack(app, "T")
    app.synth()
    (found,) = [p for p in tmp_path.glob("asset.*/config.json")]
    return json.loads(found.read_text())


def test_the_demo_flag_is_written_to_config_json(tmp_path: Path) -> None:
    assert config_json(tmp_path / "off")["demo"] is False
    assert config_json(tmp_path / "on", demo="true")["demo"] is True


@pytest.mark.parametrize("bad", [0, 0.0, False, "0", 8000.01, "8000.01"])
def test_a_falsy_or_out_of_range_cap_is_refused_not_ignored(bad: object) -> None:
    with pytest.raises(ValueError, match="maxAmountMxn"):
        Template.from_stack(TratoSeguroStack(App(context={"maxAmountMxn": bad}), "T"))


@pytest.mark.parametrize("good", [100, "100"])
def test_a_numeric_cap_reaches_the_lambdas(good: object) -> None:
    t = Template.from_stack(TratoSeguroStack(App(context={"maxAmountMxn": good}), "T"))
    assert all(v["MAX_AMOUNT_MXN"] == "100" for v in env_of(t) if "TABLE_NAME" in v)


def test_config_json_carries_the_cap_from_the_same_context(tmp_path: Path) -> None:
    assert config_json(tmp_path / "default")["maxAmount"] == "8000.00"
    assert config_json(tmp_path / "set", maxAmountMxn="100")["maxAmount"] == "100.00"


def test_the_stage_waits_for_the_webhook_route() -> None:
    t = synth()
    (route_id,) = [
        k
        for k, r in t.find_resources("AWS::ApiGatewayV2::Route").items()
        if r["Properties"]["RouteKey"] == "POST /webhooks/pey"
    ]
    (stage,) = t.find_resources("AWS::ApiGatewayV2::Stage").values()
    assert route_id in stage["DependsOn"]
