"""A new version must reach installed phones: web files and the manifest are served no-cache."""

import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from stack import TratoSeguroStack


@pytest.fixture(scope="module")
def template() -> Template:
    return Template.from_stack(TratoSeguroStack(App(), "H"))


def test_two_deployments_both_no_cache_and_the_manifest_has_its_type(template: Template) -> None:
    deploys = template.find_resources("Custom::CDKBucketDeployment")
    assert len(deploys) == 2
    by_id = {k: v["Properties"] for k, v in deploys.items()}
    web = next(p for k, p in by_id.items() if k.startswith("WebDeploy"))
    manifest = next(p for k, p in by_id.items() if k.startswith("ManifestDeploy"))
    assert web["SystemMetadata"]["cache-control"] == "no-cache"
    assert "content-type" not in web["SystemMetadata"]
    assert web.get("Prune", True) is True
    assert manifest["SystemMetadata"]["cache-control"] == "no-cache"
    assert manifest["SystemMetadata"]["content-type"] == "application/manifest+json"
    assert manifest["Prune"] is False
