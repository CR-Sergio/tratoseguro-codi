"""`pnpm py:check` (step "bounty audit"): prove the pey bounty stack from the synthesized template, not from prose.

Bounty rules (pey.build/prizes): the whole project deploys with AWS CDK; APIs are Lambda + API
Gateway with Python functions; data lives in DynamoDB. Reads cdk.out/*.template.json.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

FORBIDDEN = {
    "AWS::RDS::DBInstance": "a relational database",
    "AWS::RDS::DBCluster": "a relational database",
    "AWS::DocDB::DBCluster": "DocumentDB",
    "AWS::ElastiCache::CacheCluster": "ElastiCache",
    "AWS::ECS::Service": "ECS containers",
    "AWS::EC2::Instance": "an EC2 instance",
    "AWS::AppRunner::Service": "App Runner",
    "AWS::ElasticBeanstalk::Environment": "Elastic Beanstalk",
    "AWS::Lightsail::Instance": "Lightsail",
    "AWS::AppSync::GraphQLApi": "AppSync (the bounty asks for API Gateway)",
}


def audit(templates: dict[str, dict[str, Any]]) -> tuple[list[str], Counter[str]]:
    errors: list[str] = []
    kinds: Counter[str] = Counter()
    for name, template in templates.items():
        for rid, res in template.get("Resources", {}).items():
            rtype: str = res["Type"]
            kinds[rtype] += 1
            if rtype == "AWS::Lambda::Function":
                runtime = str(res.get("Properties", {}).get("Runtime", ""))
                if not runtime.startswith("python"):
                    errors.append(
                        f"{name}/{rid}: Lambda runtime '{runtime}'. The bounty needs Python functions: use "
                        f"lambda_.Runtime.PYTHON_3_13, and avoid CDK helpers that add Node custom resources "
                        f"(auto_delete_objects, log_retention)."
                    )
            if rtype in FORBIDDEN:
                errors.append(f"{name}/{rid}: {FORBIDDEN[rtype]}. The bounty stack is Lambda + API Gateway + DynamoDB.")
            proxy = res.get("Properties", {}).get("IntegrationType") == "AWS_PROXY"
            if rtype == "AWS::ApiGatewayV2::Integration" and not proxy:
                errors.append(f"{name}/{rid}: API integration is not a Lambda proxy. Route every API to a Lambda.")
    if kinds["AWS::ApiGatewayV2::Api"] + kinds["AWS::ApiGateway::RestApi"] == 0:
        errors.append("No API Gateway in the template. Add an HttpApi in infra/stack.py.")
    if kinds["AWS::DynamoDB::Table"] == 0:
        errors.append("No DynamoDB table in the template. Data lives in DynamoDB (dynamodb.Table).")
    if kinds["AWS::Lambda::Function"] == 0:
        errors.append("No Lambda functions in the template.")
    return errors, kinds


def main(out_dir: str = "cdk.out") -> int:
    files = sorted(Path(out_dir).glob("*.template.json"))
    if not files:
        print(f"No templates in {out_dir}. Run `pnpm synth` first.", file=sys.stderr)  # noqa: T201
        return 1
    errors, kinds = audit({f.name: json.loads(f.read_text()) for f in files})
    for e in errors:
        print(e, file=sys.stderr)  # noqa: T201
    if not errors:
        lambdas = kinds["AWS::Lambda::Function"]
        print(  # noqa: T201
            f"bounty audit OK: {lambdas} Lambda (all python), {kinds['AWS::ApiGatewayV2::Api']} HTTP API, "
            f"{kinds['AWS::DynamoDB::Table']} DynamoDB table, {sum(kinds.values())} resources"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
