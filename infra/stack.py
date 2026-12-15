"""The whole deployable project in one CDK stack: HTTP API + 4 Python Lambdas + 1 DynamoDB table +
EventBridge Scheduler group + S3/CloudFront frontend. No Docker bundling: the Lambdas use only the
stdlib and the boto3 that ships in the Python runtime, so the asset is the backend/ folder as is."""

# jsii interfaces (IPrincipal, IFunction) are nominal Protocols pyright cannot match; CDK checks at synth.
# pyright: reportArgumentType=false

from __future__ import annotations

from pathlib import Path

from aws_cdk import CfnOutput, Duration, RemovalPolicy, Stack
from aws_cdk import aws_apigatewayv2 as apigw
from aws_cdk import aws_apigatewayv2_integrations as integrations
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_cloudfront_origins as origins
from aws_cdk import aws_dynamodb as dynamodb
from aws_cdk import aws_iam as iam
from aws_cdk import aws_lambda as lambda_
from aws_cdk import aws_lambda_event_sources as sources
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment as s3deploy
from aws_cdk import aws_scheduler as scheduler
from aws_cdk import aws_secretsmanager as secretsmanager
from constructs import Construct

from trato.config import PRIVACY_VERSION, parse_contact_email, parse_max_amount, parse_mediators
from trato.domain.money import to_decimal_string

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = lambda_.Runtime.PYTHON_3_13
PEY_SECRET_NAME = "tratoseguro/pey"  # noqa: S105 - a name, not a value
# Stage-wide limits for every public route (one bucket for the whole API, not per caller). 20 req/s sustained
# covers ~60 phones polling a deal every 3 s; burst 40 absorbs a page load. A hostile caller can spend the
# bucket, but cannot run up cost beyond 20 req/s of 256 MB Lambdas.
DEFAULT_RATE, DEFAULT_BURST = 20, 40
# The pey webhook has its own route-level bucket, so public traffic can never starve a real payment notice.
WEBHOOK_RATE, WEBHOOK_BURST = 100, 200
WEBHOOK_ROUTE_KEY = "POST /webhooks/pey"


def _limit(scope: Construct, key: str, default: int) -> int:
    raw = scope.node.try_get_context(key)
    if raw is None:
        return default
    try:
        value = int(str(raw))
    except ValueError:
        value = 0
    if value < 1:
        raise ValueError(f"CDK context {key}={raw!r} must be a whole number of at least 1; e.g. -c {key}={default}")
    return value


class TratoSeguroStack(Stack):
    def __init__(
        self,
        scope: Construct,
        cid: str,
        *,
        demo_hour_ms: int = 3_600_000,
        pey_secret_name: str = PEY_SECRET_NAME,
        **kwargs: object,
    ) -> None:
        super().__init__(scope, cid, **kwargs)
        raw_cap = self.node.try_get_context("maxAmountMxn")  # None means unset; 0 and False are values, and refused
        cap = parse_max_amount(None if raw_cap is None else str(raw_cap))  # refuses 1.00..8000.00 breaches at synth
        max_amount = None if raw_cap is None else str(raw_cap).strip()
        raw_mediators = self.node.try_get_context(
            "mediators"
        )  # <accountId>:<fingerprint> from GET /me; never in the repo
        mediators = parse_mediators(None if raw_mediators is None else str(raw_mediators))  # a bad id fails synth

        raw_contact = self.node.try_get_context("contactEmail")  # public: the privacy notice shows it
        contact_email = parse_contact_email(None if raw_contact is None else str(raw_contact))

        table = dynamodb.Table(
            self,
            "Table",
            partition_key=dynamodb.Attribute(name="pk", type=dynamodb.AttributeType.STRING),
            sort_key=dynamodb.Attribute(name="sk", type=dynamodb.AttributeType.STRING),
            billing_mode=dynamodb.BillingMode.PAY_PER_REQUEST,
            stream=dynamodb.StreamViewType.NEW_IMAGE,
            time_to_live_attribute="ttl",
            point_in_time_recovery_specification=dynamodb.PointInTimeRecoverySpecification(
                point_in_time_recovery_enabled=True
            ),
            removal_policy=RemovalPolicy.RETAIN,  # the ledger is never deleted by a stack update
        )
        # A human creates this secret by hand ({"apiKey": "...", "webhookSecret": "whsec_..."}); the stack
        # only references it by name, so no value is generated or written into the template.
        # The Lambdas fail with the create-secret command if it is missing (trato.adapters.aws).
        pey_secret = secretsmanager.Secret.from_secret_name_v2(self, "PeySecret", pey_secret_name)
        group = scheduler.CfnScheduleGroup(self, "Timers", name=f"{cid}-timers")

        code = lambda_.Code.from_asset(
            str(ROOT / "backend"), exclude=["tests", "**/__pycache__", "**/*.pyc", ".pytest_cache"]
        )

        def fn(name: str, handler: str, timeout_s: int = 10) -> lambda_.Function:
            f = lambda_.Function(
                self,
                name,
                runtime=RUNTIME,
                architecture=lambda_.Architecture.ARM_64,
                handler=handler,
                code=code,
                memory_size=256,
                timeout=Duration.seconds(timeout_s),
                environment={
                    "TABLE_NAME": table.table_name,
                    "PEY_SECRET_NAME": pey_secret_name,
                    "SCHEDULE_GROUP": group.ref,
                    "DEMO_HOUR_MS": str(demo_hour_ms),
                    **({"MAX_AMOUNT_MXN": max_amount} if max_amount is not None else {}),
                },
            )
            table.grant_read_write_data(f)
            pey_secret.grant_read(f)
            return f

        api_fn = fn("ApiFn", "trato.handlers.api.handler")
        # Photos of the item: private, content-addressed. `pending/` holds uploads no deal has named yet.
        photos = s3.Bucket(
            self,
            "Photos",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
            lifecycle_rules=[s3.LifecycleRule(prefix="pending/", expiration=Duration.days(1))],
            removal_policy=RemovalPolicy.RETAIN,  # sealed photos are evidence; a stack update never deletes them
        )
        photos.grant_read_write(api_fn)  # read, write and copy (copy is read + write) for this Lambda only
        api_fn.add_environment("PHOTOS_BUCKET", photos.bucket_name)
        api_fn.add_environment(
            "MEDIATOR_ACCOUNT_IDS", ",".join(f"{a}:{c}" for a, ids in sorted(mediators.items()) for c in sorted(ids))
        )
        # Email codes go out through SES from one verified sender. Set it with `cdk synth -c mailFrom=...`; the
        # placeholder keeps `pnpm synth` offline. Verifying it in SES (and leaving the sandbox) is a human step.
        demo = str(self.node.try_get_context("demo")).lower() in ("true", "1", "yes")
        mail_from = str(self.node.try_get_context("mailFrom") or "no-reply@example.invalid")
        api_fn.add_environment("MAIL_FROM", mail_from)
        api_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["ses:SendEmail"],
                resources=[f"arn:aws:ses:{self.region}:{self.account}:identity/{mail_from}"],
            )
        )
        webhook_fn = fn("PeyWebhookFn", "trato.handlers.pey_webhook.handler")
        outbox_fn = fn("OutboxFn", "trato.handlers.outbox.handler", timeout_s=30)
        timers_fn = fn("TimersFn", "trato.handlers.timers.handler")

        scheduler_role = iam.Role(self, "SchedulerRole", assumed_by=iam.ServicePrincipal("scheduler.amazonaws.com"))
        timers_fn.grant_invoke(scheduler_role)
        outbox_fn.add_environment("TIMERS_FUNCTION_ARN", timers_fn.function_arn)
        outbox_fn.add_environment("SCHEDULER_ROLE_ARN", scheduler_role.role_arn)
        outbox_fn.add_to_role_policy(
            iam.PolicyStatement(
                actions=["scheduler:CreateSchedule"],
                resources=[f"arn:aws:scheduler:{self.region}:{self.account}:schedule/{group.ref}/*"],
            )
        )
        outbox_fn.add_to_role_policy(iam.PolicyStatement(actions=["iam:PassRole"], resources=[scheduler_role.role_arn]))
        outbox_fn.add_event_source(
            sources.DynamoEventSource(
                table,
                starting_position=lambda_.StartingPosition.TRIM_HORIZON,
                batch_size=10,
                retry_attempts=20,
                report_batch_item_failures=True,
                filters=[
                    lambda_.FilterCriteria.filter(
                        {
                            "eventName": lambda_.FilterRule.is_equal("INSERT"),
                            "dynamodb": {"Keys": {"sk": {"S": lambda_.FilterRule.begins_with("OUTBOX#")}}},
                        }
                    )
                ],
            )
        )

        api = apigw.HttpApi(
            self,
            "Api",
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=["*"],
                allow_methods=[
                    apigw.CorsHttpMethod.GET,
                    apigw.CorsHttpMethod.POST,
                    apigw.CorsHttpMethod.PATCH,
                    apigw.CorsHttpMethod.PUT,
                    apigw.CorsHttpMethod.DELETE,
                ],
                allow_headers=["authorization", "content-type", "x-trato-session"],
            ),
        )
        deals = integrations.HttpLambdaIntegration("DealsIntegration", api_fn)
        api.add_routes(path="/photos", methods=[apigw.HttpMethod.POST], integration=deals)
        api.add_routes(path="/deals", methods=[apigw.HttpMethod.POST], integration=deals)
        api.add_routes(path="/deals/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST], integration=deals)
        for route in ("/auth/{proxy+}", "/mediation/{proxy+}"):
            api.add_routes(path=route, methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST], integration=deals)
        profile_methods = [apigw.HttpMethod.PATCH, apigw.HttpMethod.PUT, apigw.HttpMethod.DELETE]
        api.add_routes(
            path="/me/{proxy+}",
            methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST, *profile_methods],
            integration=deals,
        )
        api.add_routes(path="/me", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST], integration=deals)
        (webhook_route,) = api.add_routes(
            path="/webhooks/pey",
            methods=[apigw.HttpMethod.POST],
            integration=integrations.HttpLambdaIntegration("PeyWebhookIntegration", webhook_fn),
        )

        rate, burst = _limit(self, "apiRateLimit", DEFAULT_RATE), _limit(self, "apiBurstLimit", DEFAULT_BURST)
        hook_rate = _limit(self, "webhookRateLimit", WEBHOOK_RATE)
        hook_burst = _limit(self, "webhookBurstLimit", WEBHOOK_BURST)
        stage = api.default_stage
        assert stage is not None
        cfn_stage = stage.node.default_child
        assert isinstance(cfn_stage, apigw.CfnStage)
        cfn_stage.default_route_settings = apigw.CfnStage.RouteSettingsProperty(
            throttling_rate_limit=rate, throttling_burst_limit=burst
        )
        # RouteSettings is a free-form map in the L1, so its keys are the CloudFormation names.
        cfn_stage.route_settings = {
            WEBHOOK_ROUTE_KEY: {"ThrottlingRateLimit": hook_rate, "ThrottlingBurstLimit": hook_burst}
        }

        cfn_stage.node.add_dependency(webhook_route)

        site = s3.Bucket(
            self,
            "Web",
            block_public_access=s3.BlockPublicAccess.BLOCK_ALL,
            enforce_ssl=True,
            encryption=s3.BucketEncryption.S3_MANAGED,
        )
        cdn = cloudfront.Distribution(
            self,
            "Cdn",
            default_root_object="index.html",
            default_behavior=cloudfront.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(site),
                viewer_protocol_policy=cloudfront.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
            ),
        )
        api_fn.add_environment("WEB_ORIGIN", f"https://{cdn.distribution_domain_name}")  # passkey relying party
        # index.html, app.js and sw.js must revalidate so installed phones get a new version (network-first worker).
        no_cache = [s3deploy.CacheControl.from_string("no-cache")]
        web_deploy = s3deploy.BucketDeployment(
            self,
            "WebDeploy",
            destination_bucket=site,
            distribution=cdn,
            cache_control=no_cache,
            sources=[
                s3deploy.Source.asset(str(ROOT / "web"), exclude=["manifest.webmanifest"]),
                s3deploy.Source.json_data(
                    "config.json",
                    {
                        "apiUrl": api.api_endpoint,
                        "demo": demo,
                        "maxAmount": to_decimal_string(cap),
                        "disputes": bool(mediators),
                        "privacyVersion": PRIVACY_VERSION,
                        **({"contactEmail": contact_email} if contact_email else {}),
                    },
                ),
            ],
        )
        manifest_deploy = s3deploy.BucketDeployment(
            self,
            "ManifestDeploy",
            destination_bucket=site,
            distribution=cdn,
            prune=False,
            cache_control=no_cache,
            content_type="application/manifest+json",
            sources=[s3deploy.Source.asset(str(ROOT / "web"), exclude=["*", "!manifest.webmanifest"])],
        )
        manifest_deploy.node.add_dependency(web_deploy)

        CfnOutput(self, "ApiUrl", value=api.api_endpoint)
        CfnOutput(self, "PeyWebhookUrl", value=f"{api.api_endpoint}/webhooks/pey")
        CfnOutput(self, "WebUrl", value=f"https://{cdn.distribution_domain_name}")
        CfnOutput(self, "PeySecretName", value=pey_secret_name)
