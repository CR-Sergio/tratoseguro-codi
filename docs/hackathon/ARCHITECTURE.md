# TratoSeguro CoDi: hackathon architecture

Goal: win 1st place general plus the Shopify and WordPress bounties at the pey hackathon
(submissions close 2026-12-12 23:59 CDMX), built by 2 humans who delegate most work to cloud agents.

## Decision

One Python codebase, one CDK app, one stack. A pure state machine (`transition`) decides every
change. One DynamoDB `TransactWriteItems` writes the new state, its ledger entries, its outbox
effects and its dedupe keys, or nothing. DynamoDB Streams runs the outbox. pey collects the money
for real (CoDi QR, signed webhook). The release is simulated (model C), behind a visible disclaimer.
The bounty connectors were dropped on 2026-12-05; the app is the whole scope. The agent harness stays TypeScript and now judges Python.

## Stack per piece

| Piece | Choice | Why |
|---|---|---|
| IaC | AWS CDK v2, Python (`infra/stack.py`) | "Todo el proyecto se despliega con CDK". Python CDK leaves no doubt about "Python". |
| Compute | 4 Lambdas, `python3.13`, arm64: `api`, `pey_webhook`, `outbox`, `timers` | Bounty asks for Python Lambdas. |
| Lambda packaging | `Code.from_asset("backend")`, stdlib + runtime boto3 only | No Docker bundling, no layers, `cdk synth` offline in 8 s. |
| API | API Gateway HTTP API (v2), Lambda proxy integrations | Cheaper and simpler than REST API; no WAF needed for a demo. |
| Data | One DynamoDB table, on-demand, Streams `NEW_IMAGE`, PITR, TTL, `RETAIN` | Bounty asks for DynamoDB. Single table keeps the transaction in one place. |
| Side effects | Streams -> `outbox` Lambda, filtered to `OUTBOX#` inserts, `ReportBatchItemFailures` | At-least-once, ordered per deal, no extra queue. |
| Timers | EventBridge Scheduler one-shot `at()` with `ActionAfterCompletion=DELETE` | Push and QR expiry produce no pey event; a timer does. DynamoDB TTL is too late to rely on. |
| Secrets | Secrets Manager `tratoseguro/pey` = `{apiKey, webhookSecret}`, created by a human; CDK references it by name | No value in code, context or template; a Lambda that finds it missing fails with the create-secret command. |
| Frontend | Static `web/index.html` on private S3 + CloudFront OAC, `config.json` written by CDK | All of it inside CDK. No build step. |
| Auth | Capability links: the seller gets a token and a one-time buyer invite; `POST /deals/<id>/join` swaps the invite for the buyer's token, once. Only the buyer token sees the CoDi charge. The table stores only SHA-256 hashes | Creating a deal in under 2 minutes, no sign-up, and the seller never holds a buyer token. Limits under "Who can pay". Cognito is post-hackathon. |
| Notifications | `Notify` effect, logged today | WhatsApp is a later task; the effect already exists. |

## Repo layout

```
backend/trato/domain/      pure: model.py, transition.py, transition_disputed.py, settle.py, edges.py, ledger.py, money.py
backend/trato/service.py   load -> transition -> commit, retry on version race
backend/trato/adapters/    store.py (DynamoDB), pey_http.py, webhooks.py, aws.py, fakes.py
backend/trato/handlers/    api.py, pey_webhook.py, outbox.py, timers.py, wiring.py
backend/tests/             pytest: unit, Hypothesis properties, slice on moto
infra/stack.py, app.py     CDK app; infra/tests asserts the template
web/                       static frontend
tools/, .agents/, .claude/ the harness (TypeScript) plus domain_purity.py and bounty_audit.py
```

## Data model (single table, `pk`/`sk` strings)

| pk | sk | Holds | Written by |
|---|---|---|---|
| `DEAL#<id>` | `META` | deal JSON (terms, frozen policy, state), `version`, token hashes, invite hash until redeemed | create; join (condition `invite = :h`); every transition (condition `version = :v`) |
| `DEAL#<id>` | `EVENT#<ver>` | event name, input, actor, time | every transition |
| `DEAL#<id>` | `LEDGER#<ver>#<n>` | one balanced ledger transaction | transitions that move money |
| `DEAL#<id>` | `OUTBOX#<ver>#<n>` | one effect: `RequestCodiCharge`, `ScheduleTimer`, `RequestPayout`, `Notify` | transitions; Streams fan out |
| `CHARGE#<codiQrId>` | `CHARGE` | deal id, QR image | `ChargeIssued` transition |
| `DEDUP#WEBHOOK#<webhook-id>` | `DEDUP` | TTL 30 days | webhook transition |
| `DEDUP#PEYTX#<transactionId>` | `DEDUP` | TTL 30 days | webhook transition |
| `DEAL#<id>` | `CASE#<ver>#<n>` | one dispute entry: by, statement, photos, time | `OpenDispute`, `AddEvidence` (in the same transaction as the state) |
| `DISPUTES` | `<openedAt>#<dealId>` | the index of every dispute, newest first on read | `OpenDispute` |
| `DEAL#<id>` | `SIG#<party>` | who signed: typed name, checkbox, template and version, time, IP, user agent, account id (the receipt shows only the first four and the time) | `Sign` (in the same transaction as the state) |
| `UNMATCHED#<transactionId>` | `UNMATCHED` | verified payment we did not apply, and why | webhook handler |

Every item but `META` is put with `attribute_not_exists(pk)`: the event log and ledger are append-only.
Money is integer centavos (`Mxn`). pey JSON is parsed with `Decimal`, never float.

## State machine (demo scope: in-person delivery)

```
Draft --Propose--> Proposed --Sign--> PartiallySigned --Sign(other party)--> AwaitingFunds
AwaitingFunds --ChargeIssued--> AwaitingFunds (QR attached)
AwaitingFunds --ChargeSettled--> AwaitingFunds (partial) | FundedInPerson (paid in full)
FundedInPerson --IssueHandoverPass(buyer)--> FundedInPerson --ConfirmHandover(seller scans)--> Settling
FundedInPerson --OpenDispute(seller, before meetup_deadline)--> Disputed (the hold stays; no meetup refund)
Disputed --AddEvidence(a party)--> Disputed
Disputed --Rule(mediator, before decide_by)--> Settling (whole amount to the seller or the buyer)
Disputed --TimerFired(DISPUTE, at decide_by)--> Settling (refund to the buyer, DISPUTE_LAPSED)
Disputed --IssueHandoverPass(buyer)--> Disputed --ConfirmHandover(seller scans)--> Settling
Settling --PayoutConfirmed(each leg)--> Closed
Proposed | PartiallySigned --Cancel(either party)--> Cancelled (no charge exists, no money moves)
AwaitingFunds --Cancel(either party)--> Cancelled (only while nothing is received; else Rejected HAS_FUNDS)
Cancelled | Closed | Expired | FundedInPerson | Disputed | Settling --ChargeSettled--> same state (late funds, refund leg)
FundedInPerson | Disputed | Closed | Expired | Cancelled --PayoutConfirmed(late leg)--> same state (LATE_REFUND)
Timers: Proposed/PartiallySigned -> Expired; AwaitingFunds -> Expired (nothing paid) or Settling
        (refund what was paid); FundedInPerson -> Settling (refund, meetup missed); Disputed -> Settling
        (refund, nobody decided by decide_by); a MEETUP timer in Disputed is a NoOp
```

`backend/trato/domain/edges.py` holds these edges as data; a property test fails on any `Changed`
result that is not one of them. Courier delivery (`FundedCourier`, `InTransit`, `Inspecting`) keeps the shape in
`docs/design/deals-domain.md` and comes after the demo path is solid. Disputes follow `docs/design/disputes.md`.

## pey realism (R2)

| pey fact | Design |
|---|---|
| QR, push or link; only collection | `RequestCodiCharge` outbox effect -> `POST /codi/qr` with `generateImage`, `expiration` = funding window, `metadata.dealId`. |
| Webhooks are Standard Webhooks | `adapters/webhooks.py` verifies HMAC over the raw body, 5-minute tolerance, several `v1,` signatures; tested against the spec's reference vector. Bad signature: 401, nothing written. |
| A webhook is a hint | The handler re-reads `GET /transaction/{id}`: must be `PAID`, same QR, same amount. The ledger uses pey's amount. A mismatch goes to `UNMATCHED#`. |
| `webhook-id` dedupes | `DEDUP#WEBHOOK#` and `DEDUP#PEYTX#` are written in the same transaction as the state change. A redelivery is a 200 with no second ledger entry. |
| A QR can be paid more than once | The domain keeps the credited `transactionId`s. A payment after funding, and the part of a payment above the amount due, go to `liability:late_funds:<deal>` (reason `LATE_FUNDS`), never to the hold. Each also gets a refund leg `<deal>:LATE:<transactionId>` to the buyer, kept in the state's `refunding` and paid by the outbox like any payout; its `PayoutConfirmed` posts `LATE_REFUND` (late_funds to clearing). |
| No idempotency keys | The outbox reloads the deal and skips `create_qr` if a QR is attached. Only a crash between pey's reply and our write can leave a second QR; a payment to it lands in `UNMATCHED#`. |
| No event for an expired or rejected push | `ScheduleTimer(FUNDING)` fires at the deadline; the domain compares against its own deadline, so a late or repeated timer is a `NoOp`. A timer already due when the outbox runs fires inline (Scheduler rejects `at()` in the past). |
| Amount limits (CoDi 8,000 MXN, MTU) | `Policy.max_amount` = 8,000.00, frozen per deal; `Propose` rejects above it. |
| No sandbox; $0.01 tests in production | The demo uses $0.01 to the team's own CLABE. Every test uses `FakePey`; no test touches the network. |

## Money correctness (R3)

- `transition` is pure, total and deterministic. `tools/domain_purity.py` rejects I/O, clock and
  random imports and any `case _:` that is not `assert_never`; pyright strict rejects a `match`
  that misses a variant.
- The ledger is double entry: `post()` builds one debit equal to the sum of credits, so a
  transaction balances by construction. Accounts: `asset:pey_clearing`, `liability:hold:<deal>`,
  `liability:payable:<party>:<deal>`, `liability:late_funds:<deal>`, `revenue:fee`. `LedgerTx` also
  refuses to exist unbalanced, whoever builds it. The hold never holds more than the deal amount.
- Hypothesis drives random input sequences (400 per run, 5000 in `check:full`) and checks: nothing
  raises; only declared edges; `Closed` absorbs; at most one settlement per hold; every transaction
  sums to zero; at close the hold is zero and settlement equals what was funded; re-delivering a fact
  changes nothing.
- `store.commit` is one `TransactWriteItems`: `META` update conditioned on `version`, plus event,
  ledger, outbox, index and dedupe puts. Tests on moto prove a stale version and a duplicate fact
  both write nothing.

### Who can pay

Money enters a deal only from the holder of the buyer token. `GET /deals/<id>` and every other
response show state to anyone with the deal id, but the charge (`qrId`, `qrString`, `qrImage`) only to
the buyer token (`view(deal, viewer)` in `backend/trato/handlers/api.py`). A second `join` gets
`409 INVITE_USED` with "do not pay", and the web page says the same. So if the seller redeems his own
invite, the only person who can see the QR is the seller himself: no third party's money can reach
that deal through the app. `test_seller_who_redeems_his_own_invite_leaves_the_real_buyer_nothing_to_pay`
replays the verifier's attack.

Honest limits. A token is a capability, not an identity: whoever opens the invite first is "the
buyer", and the app cannot tell the real buyer from the seller on a second phone. The seller can still
screenshot his own QR and send it to a victim outside the app. The victim's page then shows "do not
pay", but nothing stops a bank app from paying a forwarded QR. There is no push charge (CoDi cobro to
a phone number) in this slice; if one is added it must go only to a phone the buyer gave at `join`.
Production needs identity: OTP on the buyer's phone at `join`, the charge bound to that phone, and
KYC for both parties through the authorized partner.

## How each judging criterion is earned

| Criterion (weight) | What the demo shows |
|---|---|
| CoDi + pey API (30 %) | A real $0.01 QR paid from a bank app; the signed webhook moves the deal to FUNDED on screen; the video also shows a second payment to the same QR (F-10) and an expired funding timer. |
| Impact (25 %) | Non-delivery fraud in second-hand sales; CoDi is irreversible, so it needs a trust layer. Regulatory path: an authorized partner (bank, IFPE, fiduciary) or a Modelo Novedoso. |
| Technical execution (15 %) | Versioned state machine, atomic writes, idempotent webhooks, property tests, the bounty audit on the synthesized template. |
| Experience (15 %) | Create a deal in one form; share a link; pay screen with amount, concept, expiry and live status. |
| Originality (15 %) | Conditional escrow with an in-person QR handover pass. Past winners were WhatsApp charges and POS. |

## Bounties (R1)

The stack (chosen for pey's bounty, kept after the bounties were dropped): everything deploys with CDK, APIs are Lambda + API Gateway in Python, data in
DynamoDB. The bounty audit step of `pnpm py:check` reads `cdk.out/*.template.json` and fails on any non-Python Lambda
(including CDK's Node custom resources), any other database or compute, a missing HTTP API or a
missing DynamoDB table. Today: 5 Lambdas (4 ours plus CDK's Python `BucketDeployment` handler).

## What stays from the TypeScript/Postgres repo and what goes

Stays: the harness (`tools/`: receipt, guard-judge, check-receipt, lint-briefs, board, dispatch,
notify, thread, context budget), the Discord PM flow, `docs/design/deals-domain.md` as the long-term
spec, the rule "every rule names an enforcer". The receipt now proves pytest bug tests too
(JUnit counts; a collection error never counts as a failing test).
Goes: `server/` (TypeScript money kernel, Postgres health), the ESLint purity and money rules (their
Python replacements are `tools/domain_purity.py`, pyright and `Mxn`), Postgres in CI and the cloud
setup (`.claude/cloud/db.sh` is now `.claude/cloud/py.sh`). B-1's brief moves to `.agents/tasks/archive/`.

## Deliberate divergences from `docs/design/deals-domain.md`

The design doc stays the long-term spec. The code differs on purpose where the hackathon slice is
smaller or the Python port is simpler. Each row is a decision, not drift; anything else that
differs is a bug.

| Design doc | Code (`backend/trato/domain/`) | Why |
|---|---|---|
| TypeScript in `server/src/modules/deals/domain/`, ESLint purity rules | Python; `tools/domain_purity.py` + pyright `reportMatchNotExhaustive` | Bounty needs Python Lambdas. |
| Branded ids, `Instant`, `Sha256Hex` | Plain `str` and `int` epoch ms; money stays a type (`Mxn`) | Brands buy little in Python; money is where a mix-up costs. |
| `Withdrawn`, `FundedCourier`, `InTransit`, `Inspecting`, `SettlementBlocked` | Not built | Demo is in-person delivery; courier comes after it. |
| `Disputed` has `holdId`, `disputeId`, and `frozenFrom`, and no deadline | `Disputed` has `answer_by` and `decide_by`, and no dispute id | The deal holds its one dispute. With a deadline, the team never holds a stranger's money without end. |
| `DisputeOpened` and `DisputeResolved` arrive from a dispute module | `OpenDispute`, `AddEvidence`, and `Rule` are deal inputs | In shape A the deal owns the decision. |
| Property 5 says that only `DisputeResolved` leads to `Settling` | A ruling, the lapse, or the scanned pass leads to `Settling` | The pass is the buyer's consent, and the lapse is the default outcome. |
| `frozenFrom` is `FundedInPerson`, `InTransit`, or `Inspecting` | Only `FundedInPerson` | Courier delivery is not built. |
| `holdId` per hold | One hold per deal: `liability:hold:<deal>` | One charge, one hold in the slice. |
| States carry no payment ids | Every state from `AwaitingFunds` on (and `Expired`) carries `credited` pey transaction ids | Dedupe a QR paid twice inside the pure function. |
| `Result<Transition, Rejected>` | `Rejected` is a third variant of `Transition` | One `match` at the call site. |
| Typed ledger effects (`LedgerOpenHold`, `LedgerAddToHold`, `LedgerSettleHold`) | One `LedgerPost(tx)` with a reason; `post()` and `LedgerTx` keep it balanced | Fewer effect types; the balance invariant is in the type. |
| `ScheduleTimer` is an in-transaction effect | Outbox effect (Scheduler is an API call); a due timer fires inline | DynamoDB cannot call Scheduler inside a transaction. |
| `LATE_FUNDS` is a `SettlementReason` (auto refund) | A ledger reason crediting `liability:late_funds:<deal>`, plus a `RequestPayout` refund leg to the buyer (F-26) | The refund is simulated like every payout (model C). Overpayment above `due` takes the same path. |
| `Sign { signature }`, `ChargeSettled { chargeId }` | `Sign { terms_hash }` (party from `ctx.actor`), `ChargeSettled { transaction_id, qr_id, amount }` | Party comes from the capability token; pey identifies payments by transaction and QR. |
| `BurnPass` effect, `HandoverProof` | `IssueHandoverPass { token_hash }` input, `ConfirmHandover { token }` | The pass hash lives in `FundedInPerson`; no separate store. |
| `DealPolicy` with rules version, inspection, ship-by, dispute windows | `Policy` with limit, proposal/funding/meetup TTLs, `qr_expiration_s` | Only what the slice uses; still frozen per deal. |
| `CATEGORIES` has `MOBILITY` and `INSTRUMENTS` | `Category` has `ELECTRONICS`, `TICKETS`, `BICYCLES`, `GENERAL` (`docs/design/contracts.md`) | Vehicles are out of scope, and a bicycle needs a serial; instruments fit `GENERAL`. |
| `Signature` carries the evidence of who agreed | `Signature` is unchanged; `RecordSignature` writes `SIG#<party>` beside it | The state drops its signatures at funding, and the receipt needs the evidence after `Closed`. |
| `RequestSeal` seals the terms | Not built: `terms_hash` seals the contract text itself (`Terms.contract`) | The hash both parties sign already covers the exact text, so no separate seal step exists. |
| `RequestSeal`, `IssueQrPass`, `StartTracking`, `OpenRatingSurvey`, `RaiseOpsAlert` | Not built; `IndexCharge` added (QR to deal index) | Out of demo scope; the webhook needs the index. |
| Properties 1-8 with fast-check | Hypothesis: 1, 2, 3, 4, 5, 6 plus "only declared edges" and "funding capped at the deal amount" | 5 is `test_dispute_properties.py` (see the Property 5 row above), 7 needs a replayable event log (events store names only), 8 needs `rules/`. |
| Parties identified by user accounts | Capability tokens; the buyer's is minted on invite redemption | No sign-up in a 2-minute deal. |

## Alternatives considered and rejected

1. **CDK in TypeScript + Python Lambdas.** Reuses the team's TypeScript, but the bounty says
   "todo el proyecto" and "funciones escritas en Python"; a judge reading a `.ts` stack can doubt it.
   Python CDK costs nothing extra here and removes the doubt.
2. **Keep the TypeScript domain and port later.** Two backends in 10 days is double the work and
   the Lambdas must be Python anyway. The TS design doc stays as the spec; the code moved.
3. **`PythonFunction` (alpha) with Docker bundling, Powertools layer.** Needs Docker at synth and a
   network-pulled image; the slice needs no third-party runtime packages. Rejected for offline synth.
4. **REST API, SQS outbox, Step Functions for timers.** More resources and more IAM for no judging
   gain. HTTP API + Streams + Scheduler do the same with fewer parts.
5. **Model A (platform custody with real payouts) or B (charge the seller's CLABE at release).** A
   risks pey's "cobrar a favor de terceros" rule and the Ley Fintech; B is no longer escrow. Model C.
6. **DynamoDB `TableV2`.** Synthesizes `AWS::DynamoDB::GlobalTable`; the classic `Table` is plainer
   evidence for "DynamoDB" in the template.
7. **Rewriting the harness in Python.** Board, dispatch, notify and the hooks already work and are
   tested; a rewrite buys nothing before Dec 12.

## Risks

- pey's webhook headers and retry policy are not fully documented; the verifier follows the spec.
- The `get_transaction` field `payableId` is assumed to be the `codiQrId`; the re-check accepts it
  missing. Confirm with the first real $0.01 payment (human task H-2).
