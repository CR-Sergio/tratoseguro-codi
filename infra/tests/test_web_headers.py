"""A new version must reach installed phones: the service worker and manifest are served no-cache."""

import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack


@pytest.fixture(scope="module")
def template() -> Template:
    return Template.from_stack(TratoSeguroStack(App(), "H"))


def test_sw_and_manifest_have_no_cache_and_the_right_type(template: Template) -> None:
    deploys = template.find_resources("Custom::CDKBucketDeployment").values()
    metas = [d["Properties"].get("SystemMetadata", {}) for d in deploys]
    meta = {m.get("content-type"): m for m in metas}
    for ctype in ("text/javascript", "application/manifest+json"):
        assert meta[ctype]["cache-control"] == "no-cache", ctype
