# Evidence

Every block is a command run in this worktree on 2026-12-01 and the tail of its real output.
Environment: Node 22.23, pnpm 10.28, Python 3.13 venv from `requirements-dev.txt`, no AWS
credentials, Docker daemon not running. No test or script reached AWS or pey.

## 1. The one gate: `pnpm check:fast` (exit 0, 41 s wall)

```
> pnpm typecheck && pnpm lint && pnpm context:check && pnpm lint:briefs && pnpm test && pnpm py:check
2 brief(s) OK
 Test Files  11 passed (11)
      Tests  88 passed (88)                       <- vitest: the TypeScript harness
> pnpm py:lint && pnpm py:types && pnpm py:domain && pnpm py:test && pnpm synth && pnpm py:bounty
All checks passed!                                <- ruff check + ruff format --check
0 errors, 0 warnings, 0 informations              <- pyright (strict on domain/, service, codec, ports, tools)
domain purity OK (6 files)                        <- tools/domain_purity.py
43 passed in 7.09s                                <- pytest
bounty audit OK: 5 Lambda (all python), 1 HTTP API, 1 DynamoDB table, 40 resources
```

Test counts: 88 vitest (harness, including a new end-to-end pytest bug receipt) and 43 pytest:
13 domain examples, 1 Hypothesis property (400 random runs of 5 to 40 inputs; final states seen:
Closed 43 %, AwaitingFunds 21 %, Expired 10 %, FundedInPerson 6 %, others), 7 Standard Webhooks
(including the spec's reference vector), 8 slice tests on moto DynamoDB, 5 CDK template assertions,
9 tool tests.

## 2. `pnpm check:full` (exit 0)

```
> pnpm check:fast && pnpm py:slow && pnpm py:controls
1 passed in 39.21s                                <- the property with 5000 random runs
ok   domain reads the clock ...                   <- the five negative controls, section 4
```

## 3. `cdk synth` offline (`pnpm synth`, ~8 s)

`cdk.out/TratoSeguro.template.json`, 40 resources:

```
  1 AWS::ApiGatewayV2::Api              4 AWS::ApiGatewayV2::Route   2 AWS::ApiGatewayV2::Integration
  1 AWS::ApiGatewayV2::Stage            1 AWS::DynamoDB::Table       5 AWS::Lambda::Function
  1 AWS::Lambda::EventSourceMapping     4 AWS::Lambda::Permission    1 AWS::Lambda::LayerVersion
  1 AWS::Scheduler::ScheduleGroup       1 AWS::SecretsManager::Secret
  1 AWS::S3::Bucket  1 AWS::S3::BucketPolicy  1 AWS::CloudFront::Distribution  1 AWS::CloudFront::OriginAccessControl
  1 Custom::CDKBucketDeployment         6 AWS::IAM::Role             6 AWS::IAM::Policy   1 AWS::CDK::Metadata
Outputs: ApiUrl, PeyWebhookUrl, WebUrl, PeySecretArn
```

Lambda runtimes: `ApiFn`, `PeyWebhookFn`, `OutboxFn`, `TimersFn` and CDK's `BucketDeployment`
handler are all `python3.13`. Routes: `POST /deals`, `GET /deals/{proxy+}`, `POST /deals/{proxy+}`,
`POST /webhooks/pey`. The table is `Retain`, with Streams `NEW_IMAGE`, PITR and TTL; the event source
mapping filters `INSERT` of `sk` starting with `OUTBOX#` (asserted in `infra/tests/test_stack.py`).

## 4. Negative controls: `pnpm py:controls` (each edit applied, rejected, restored byte for byte)

```
ok   domain reads the clock: `pnpm -s py:domain` exit 1
     backend/trato/domain/transition.py:10: imports 'time'. domain/ does no I/O, reads no clock and draws
     no randomness. Do the I/O in trato/adapters or trato/handlers and pass the value in (time comes in as ctx.now).
ok   a state is missing from the match: `pnpm -s py:types` exit 1
     backend/trato/domain/transition.py:81:26 - error: Argument of type "Settling" cannot be assigned to
     parameter "arg" of type "Never" in function "assert_never"
ok   a wildcard case swallows new inputs: `pnpm -s py:domain` exit 1
     backend/trato/domain/transition.py:254: `case _:` swallows variants. List every variant (A() | B(): ...)
     and end with `case _: assert_never(x)` so a new variant breaks the type check.
ok   release pays the seller twice: `.venv/bin/pytest -x -q backend/tests/test_properties.py backend/tests/test_slice.py` exit 1
     FAILED backend/tests/test_properties.py::test_random_runs_keep_every_invariant
ok   a Node custom resource enters the stack: `pnpm -s synth >/dev/null && pnpm -s py:bounty` exit 1
     TratoSeguro.template.json/CustomS3AutoDeleteObjectsCustomResourceProviderHandler9D90184F: Lambda runtime
     'nodejs24.x'. The bounty needs Python functions: use lambda_.Runtime.PYTHON_3_13, and avoid CDK helpers
     that add Node custom resources (auto_delete_objects, log_retention).
```

`git status` after the run: clean. The controls live in `tools/negative_controls.py`, so a reviewer
reruns them instead of trusting this page.

## 5. The slice, end to end (`backend/tests/test_slice.py::test_full_slice_create_to_closed`)

Through the real Lambda handlers on moto DynamoDB, `FakePey` and `env.drain()` standing in for Streams:
`POST /deals` (amount "0.01") -> seller signs -> buyer signs -> outbox creates the QR with
`metadata.dealId` and schedules FUNDING -> FakePey pays the QR and returns the signed webhook ->
`POST /webhooks/pey` answers `{"result": "Funded"}` -> buyer issues the handover pass -> seller confirms
-> outbox simulated payout -> `Closed`, status `RELEASED`. Asserted: event log
`Proposed, Signed, BothSigned, ChargeIssued, Funded, PassIssued, Settling, Closed`; ledger
`FUNDING, HANDOVER_CONFIRMED, PAYOUT`, each summing to zero; hold and clearing balances zero.
Also asserted: a redelivered webhook gives `noop DUPLICATE_FACT` and no second ledger entry; a tampered
body is 401 and changes nothing; a webhook pey does not confirm on re-check is parked; a second payment
to the same QR is never a second funding; a redelivered outbox item never creates a second QR; a stale
version and an already-applied pey transaction both make `TransactWriteItems` write nothing.

## 6. Is F-10 doable from the repo alone? (author dry run, not an independent worker)

I cloned this branch to `/tmp/f10`, branch `agent/F-10-late-funds`, and followed only
`.agents/tasks/F-10.md`. Result: 6 files changed, 118 insertions, 19 deletions, one new test file, no
existing test edited, no judge file touched.

```
$ pnpm receipt F-10
ok   pnpm check:fast
ok   .venv/bin/pytest backend/tests/test_late_funds.py
ok   pnpm py:slow
receipt OK for d1d5c066307d273c619eb97c4fbd178bc39dcaea
```

Writing the brief first exposed two existing tests that pinned the pre-F-10 behavior
(`LATE_FUNDS_UNHANDLED`, "Closed never changes"); a worker could not have edited them. Both now
assert the behavior that holds before and after F-10. The dry run is not committed here, so F-10
stays open for a real worker.

## 7. Receipts still work, now for pytest

`tools/__tests__/receipt-pytest.test.ts` builds a throwaway repo with a Python bug, a `test_*_bug_2.py`
test and a fix, runs `node tools/receipt.ts B-2`, and asserts `receipt OK`: the test failed on the
base commit (1 failed, 0 collection errors) and passed on HEAD. A collection error counts as "not
loaded", never as proof.
