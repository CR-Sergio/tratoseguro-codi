# Evidence

Every block is a command run on branch `hack/final` on 2026-12-01 and the tail of its real output.
Environment: Node 22.23, pnpm 10.28, Python 3.13 venv from `requirements-dev.txt`, no AWS
credentials, Docker daemon not running. No test or script reached AWS or pey: the `no_network`
pytest plugin (`tools/no_network.py`) refuses every socket connect and DNS lookup.

## 1. The one gate: `pnpm check:fast` (exit 0, 39 s wall)

```
> pnpm typecheck && pnpm lint && pnpm context:check && pnpm lint:briefs && pnpm test && pnpm py:check
1 brief(s) OK
 Test Files  11 passed (11)
      Tests  89 passed (89)                       <- vitest: the TypeScript harness
ok   ruff lint (0.0s)  All checks passed!         <- python3 tools/check_py.py from here on
ok   ruff format (0.0s)  66 files already formatted
ok   pyright (12.3s)  0 errors, 0 warnings, 0 informations
ok   domain purity (0.0s)  domain purity OK (6 files)
ok   pytest (8.6s)  72 passed in 7.42s
ok   cdk synth (4.2s)  86 feature flags are not configured. Run 'cdk flags --unstable=flags' to learn more.
ok   bounty audit (0.0s)  bounty audit OK: 5 Lambda (all python), 1 HTTP API, 1 DynamoDB table, 39 resources
```

A failing step prints its last 40 lines and a `fix:` line, and the runner keeps going, so one run
shows every problem. From a fresh clone, `pnpm install --frozen-lockfile && sh .claude/cloud/py.sh`
then `pnpm check:fast` passed in 57 s wall including the install.

Test counts: 89 vitest and 72 pytest: 12 domain examples, 4 overpayment, 5 late funds, 2 ledger
guard, 1 Hypothesis property (400 runs; 5000 in check:full), 7 Standard Webhooks, 8 slice on moto,
5 buyer invite, 3 timers, 6 pey secret, 8 CDK template, 11 tool tests.

## 2. `pnpm check:full` (exit 0, 2 min 13 s wall)

```
> pnpm check:fast && pnpm py:full
ok   properties x5000 (39.4s)  1 passed in 38.00s
ok   negative controls (52.3s)  6 of 6 negative controls rejected
```

## 3. `cdk synth` offline (`pnpm synth`, about 4 s)

`cdk.json` runs `python3 infra/app.py`, which re-execs under `.venv` (or prints the setup command).
`cdk.out/TratoSeguro.template.json`, 39 resources:

```
  1 AWS::ApiGatewayV2::Api   4 AWS::ApiGatewayV2::Route   2 AWS::ApiGatewayV2::Integration   1 AWS::ApiGatewayV2::Stage
  1 AWS::DynamoDB::Table     5 AWS::Lambda::Function      1 AWS::Lambda::EventSourceMapping  4 AWS::Lambda::Permission
  1 AWS::Lambda::LayerVersion  1 AWS::Scheduler::ScheduleGroup  6 AWS::IAM::Role  6 AWS::IAM::Policy
  1 AWS::S3::Bucket  1 AWS::S3::BucketPolicy  1 AWS::CloudFront::Distribution  1 AWS::CloudFront::OriginAccessControl
  1 Custom::CDKBucketDeployment  1 AWS::CDK::Metadata
Outputs: ApiUrl, PeyWebhookUrl, WebUrl, PeySecretName
```

No `AWS::SecretsManager::Secret`: the stack references `tratoseguro/pey` by name and the Lambdas get
`PEY_SECRET_NAME` (asserted in `infra/tests/test_stack.py`). Routes: `POST /deals`,
`GET /deals/{proxy+}`, `POST /deals/{proxy+}`, `POST /webhooks/pey`; the test requires these as a
subset and checks that every route, including ones later tasks add, proxies to a Python Lambda.

## 4. Negative controls: `python3 tools/negative_controls.py` (each edit applied, rejected, restored)

```
ok   domain reads the clock: `python3 tools/check_py.py purity` exit 1
     backend/trato/domain/transition.py:10: imports 'time'. domain/ does no I/O, reads no clock and draws
     no randomness. Do the I/O in trato/adapters or trato/handlers and pass the value in (time comes in as ctx.now).
ok   a state is missing from the match: `python3 tools/check_py.py pyright` exit 1
     backend/trato/domain/transition.py:81:26 - error: Argument of type "Settling" cannot be assigned to
     parameter "arg" of type "Never" in function "assert_never"
ok   a wildcard case swallows new inputs: `python3 tools/check_py.py purity` exit 1
     backend/trato/domain/transition.py:273: `case _:` swallows variants. List every variant (A() | B(): ...)
     and end with `case _: assert_never(x)` so a new variant breaks the type check.
ok   release pays the seller twice: `python3 tools/check_py.py pytest` exit 1
     FAILED backend/tests/test_late_funds.py::test_slice_second_payment_is_on_the_ledger_and_deal_still_closes
ok   post() builds an unbalanced ledger transaction: `python3 tools/check_py.py pytest` exit 1
     E           trato.domain.ledger.UnbalancedLedger: ledger transaction FUNDING sums to 1 centavos, not 0
ok   a Node custom resource enters the stack: `python3 tools/check_py.py synth bounty` exit 1
     TratoSeguro.template.json/CustomS3AutoDeleteObjectsCustomResourceProviderHandler9D90184F: Lambda runtime
     'nodejs24.x'. The bounty needs Python functions: use lambda_.Runtime.PYTHON_3_13, and avoid CDK helpers
     that add Node custom resources (auto_delete_objects, log_retention).
6 of 6 negative controls rejected
```

Each control goes through the real gate step, so it also proves the runner surfaces the message.
`git status` after the run: clean.

## 5. Fixes on this branch, each with a test that failed on the code before it

| Fix | Test | Failed before with |
|---|---|---|
| Seller got the buyer token | `backend/tests/test_invite.py` | `buyerToken` in the create response; `KeyError: 'invite'` |
| Overpayment released to the seller | `backend/tests/test_overpayment.py`, property `funding is capped at the deal amount` | `centavos: 160000 != 150000` |
| Scheduler `at()` in the past retried forever | `backend/tests/test_timers.py` | `batchItemFailures` not empty |
| CDK made the pey secret | `infra/tests/test_stack.py::test_no_secret_value_is_in_the_template` | Secret resource in the template |
| Exact route set blocked F-11 | `infra/tests/test_stack.py::test_every_route_is_a_proxy_to_a_python_lambda` | (new route now passes; a Node route fails it) |
| Line pointers drifted in F-10 | `tools/__tests__/lint-briefs.test.ts` | `lint:briefs` flagged all 7 line pointers in F-10's brief |

## 6. The slice, end to end (`backend/tests/test_slice.py::test_full_slice_create_to_closed`)

Through the real Lambda handlers on moto DynamoDB, `FakePey` and `env.drain()` standing in for Streams:
`POST /deals` (amount "0.01", returns `sellerToken` and a one-time `invite`) -> `POST /deals/<id>/join`
(buyer token) -> seller signs -> buyer signs -> outbox creates the QR and schedules FUNDING -> FakePey
pays the QR and returns the signed webhook -> `{"result": "Funded"}` -> buyer issues the handover
pass -> seller confirms -> simulated payout -> `Closed`, status `RELEASED`. Event log and ledger
(`FUNDING, HANDOVER_CONFIRMED, PAYOUT`, each summing to zero) asserted; a redelivered webhook, a
tampered body, a re-check mismatch, a second payment, a redelivered outbox item and a stale version
all write nothing extra.

## 7. F-10 was done by an independent worker from the repo alone

Trial worker (Sonnet, fresh session) on candidate-1: receipt OK at 6321ae3, about 4 minutes. That
work is commit eb357bd on this branch; its brief is now `.agents/tasks/archive/F-10.md`. The
friction it reported (no `pnpm install` in worker.md, drifted line pointers, detached HEAD) is
fixed in `.agents/worker.md` and `tools/lint-briefs.ts`.

## 8. Receipts still work, now for pytest

`tools/__tests__/receipt-pytest.test.ts` builds a throwaway repo with a Python bug, a `test_*_bug_2.py`
test and a fix, runs `node tools/receipt.ts B-2`, and asserts `receipt OK`: the test failed on the
base commit and passed on HEAD. A collection error counts as "not loaded", never as proof.
