# Deals domain: the contract agents build against

Source: ARQUITECTURA-Y-PROCESO §7 and §11.3 (claude.ai Project). This file is the copy that cloud
workers can read. If the code and this file disagree, stop and report it. Do not change either one
to match the other without a human.

## Where things go

| Piece | Path | Owner |
|---|---|---|
| Brands, `Instant`, `Hours`, ids, `Sha256Hex`, `Party`, `DeliveryMode`, `Category` | `server/src/kernel/` | kernel |
| `DealPolicy` (type only until the rules module exists) | `server/src/modules/rules/domain/deal-policy.ts` | rules |
| `DealState`, `DealInput`, effects, `transition`, `TRANSITION_EDGES` | `server/src/modules/deals/domain/` | deals |
| Public surface | `server/src/modules/<name>/index.ts` (the only import other modules use) | each module |

`domain/` is pure: no I/O, no clock, no randomness (lint rule `domain-is-pure`). `now` comes in
through `ctx`. Every `switch` over a union is exhaustive with no swallowing `default` (lint rule 19).
Money is `Mxn` from `server/src/kernel/money.ts`, never `number`. Files in `domain/` stay under 400
lines; split `transition` by state (`transition/<state>.ts`) before that.

## Kernel types

```ts
type Brand<T, B extends string> = T & { readonly __brand: B };
export type TenantId, UserId, DealId, ContractId, DisputeId, ChargeId, PayoutId, HoldId,
  LedgerTxId, RulesVersionId, Sha256Hex, IdempotencyKey;            // each Brand<string, '<Name>'>
export type Instant = Brand<number, 'EpochMs'>; export type Hours = Brand<number, 'Hours'>;
export interface Clock { now(): Instant }
export const CATEGORIES = ['ELECTRONICS', 'TICKETS', 'MOBILITY', 'INSTRUMENTS', 'GENERAL'] as const;
export type Party = 'BUYER' | 'SELLER';
export type DeliveryMode = 'IN_PERSON_QR' | 'COURIER_TRACKED';
```

Brands are built only by parse functions at the boundary (for example `sha256Hex(s): Result<Sha256Hex, ...>`).

## Frozen policy

The deal stores the policy it was proposed under. Limits, windows and fees are never literals in code.

```ts
export interface DealPolicy {
  readonly rulesVersionId: RulesVersionId;
  readonly maxDealAmount: Mxn;
  readonly inspectionHoursOptions: readonly Hours[];   // in person [0], courier [24, 48]
  readonly proposalTtl: Hours; readonly fundingTtl: Hours;
  readonly shipBy: Hours; readonly meetupBy: Hours;
  readonly disputeResponseWithin: Hours;
  // fee, fundingOptions, requiredKyc: added when rules/ is built
}
```

## Deal state (discriminated union)

```ts
export type DealState =
  // before money
  | { kind: 'Draft' }                                                                   // SRS: CREATED
  | { kind: 'Proposed'; termsHash: Sha256Hex; expiresAt: Instant }
  | { kind: 'PartiallySigned'; termsHash: Sha256Hex; expiresAt: Instant; first: Signature }
  | { kind: 'Expired'; at: Instant }
  | { kind: 'Withdrawn'; by: Party; at: Instant }
  // money coming in
  | { kind: 'AwaitingFunds'; termsHash: Sha256Hex; signatures: readonly [Signature, Signature];
      due: Mxn; received: Mxn; fundingDeadline: Instant }                               // SRS: SIGNED
  // money held
  | { kind: 'FundedInPerson'; holdId: HoldId; funded: Mxn; meetupDeadline: Instant; pendingCancel: Party | null }
  | { kind: 'FundedCourier';  holdId: HoldId; funded: Mxn; shipByDeadline: Instant; pendingCancel: Party | null }
  | { kind: 'InTransit';  holdId: HoldId; funded: Mxn; shipmentId: string }
  | { kind: 'Inspecting'; holdId: HoldId; funded: Mxn; inspectionDeadline: Instant }   // SRS: VERIFIED
  | { kind: 'Disputed';   holdId: HoldId; funded: Mxn; disputeId: DisputeId;
      frozenFrom: 'FundedInPerson' | 'InTransit' | 'Inspecting' }                       // no deadline: frozen
  // money going out
  | { kind: 'Settling'; holdId: HoldId; settlement: Settlement; payouts: readonly PayoutLeg[] }
  | { kind: 'SettlementBlocked'; holdId: HoldId; settlement: Settlement; failed: PayoutLeg; reason: string }
  | { kind: 'Closed'; settlement: Settlement; closedAt: Instant };                       // terminal

export type Signature = { party: Party; termsHash: Sha256Hex; at: Instant };
export type Settlement = { toSeller: Mxn; toBuyer: Mxn; fee: Mxn; reason: SettlementReason }; // sum = funded
export type SettlementReason = 'HANDOVER_CONFIRMED' | 'INSPECTION_LAPSED' | 'MUTUAL_CANCEL'
  | 'SHIP_DEADLINE_MISSED' | 'MEETUP_DEADLINE_MISSED' | 'FUNDING_LAPSED_PARTIAL' | 'LATE_FUNDS' | 'DISPUTE_RULING';
export declare function closedAs(s: Settlement): 'RELEASED' | 'REFUNDED' | 'SPLIT';
export declare function toPublicStatus(s: DealState): PublicStatus;   // the API speaks SRS words
```

The union makes these impossible: funding with one signature (`AwaitingFunds` needs two over the
same `termsHash`), an in-person deal `InTransit` (only reachable from `FundedCourier`), releasing
money during a dispute (`Disputed` has no deadline, so `TimerFired` there is a `NoOp`).

## Inputs, effects, transition

```ts
export type DealInput =
  | { kind: 'Propose' } | { kind: 'Sign'; signature: Signature } | { kind: 'Withdraw' }
  | { kind: 'RequestCancel' } | { kind: 'AcceptCancel' }
  | { kind: 'RegisterShipment'; shipmentId: string } | { kind: 'ConfirmHandover'; proof: HandoverProof }
  | { kind: 'ChargeSettled'; chargeId: ChargeId; amount: Mxn }
  | { kind: 'ShipmentDelivered'; shipmentId: string; at: Instant }
  | { kind: 'DisputeOpened'; disputeId: DisputeId } | { kind: 'DisputeResolved'; disputeId: DisputeId; ruling: Ruling }
  | { kind: 'PayoutConfirmed'; payoutId: PayoutId } | { kind: 'PayoutFailed'; payoutId: PayoutId; reason: string }
  | { kind: 'RiskRetryPayout'; payoutId: PayoutId }
  | { kind: 'TimerFired'; timer: TimerKind };     // carries no deadline: compared against the current state

export type InTxEffect =
  | { kind: 'LedgerOpenHold' | 'LedgerAddToHold'; holdId: HoldId; amount: Mxn; chargeId: ChargeId }
  | { kind: 'LedgerSettleHold'; holdId: HoldId; settlement: Settlement }
  | { kind: 'BurnPass'; tokenHash: Sha256Hex }
  | { kind: 'ScheduleTimer'; timer: TimerKind; at: Instant };
export type OutboxEffect =
  | { kind: 'RequestCodiCharge'; amount: Mxn; seq: number } | { kind: 'RequestPayout'; leg: PayoutLeg }
  | { kind: 'RequestSeal'; termsHash: Sha256Hex } | { kind: 'IssueQrPass' }
  | { kind: 'StartTracking'; shipmentId: string } | { kind: 'Notify'; template: NotificationTemplate; to: Party }
  | { kind: 'OpenRatingSurvey'; at: Instant } | { kind: 'RaiseOpsAlert'; code: OpsAlertCode };

export type Transition =
  | { kind: 'Changed'; next: DealState; event: DealEvent; effects: readonly (InTxEffect | OutboxEffect)[] }
  | { kind: 'NoOp'; why: 'STALE_TIMER' | 'DUPLICATE_FACT' };
export declare function transition(deal: Deal, input: DealInput, ctx: { now: Instant; actor: Actor })
  : Result<Transition, TransitionRejected>;      // pure, total, deterministic; never throws
export const TRANSITION_EDGES: readonly EdgeSpec[];   // edges as data: model-based tests and TLA+ sync
```

`Result` is `server/src/kernel/result.ts`. `transition` returns `Rejected` for an input the state
does not accept and `NoOp` for a stale timer or a fact it already applied. Every `Changed` result
matches one entry of `TRANSITION_EDGES`, and a test checks that.

## Late funds (F-26)

Money that reaches a deal that can no longer use it (a payment on a stale QR, a second payment, the excess of an
overpayment, a payment after a cancel) is ledgered as `LATE_FUNDS` into `liability:late_funds:<deal>` and goes
back to the buyer by itself:

- Each such `transactionId` gets one refund leg `PayoutLeg("<deal>:LATE:<transactionId>", BUYER, amount)` with a
  `RequestPayout`, kept in `refunding` on `FundedInPerson`, `Settling`, `Closed`, `Expired` and `Cancelled`
  (carried through every transition, default `()` so deals stored earlier still decode).
- `PayoutConfirmed` for a pending late leg posts `LATE_REFUND` (late_funds to clearing) and removes the leg. In
  `Settling` the settlement legs match first; the deal closes when they are paid and late legs still pending move
  into `Closed`. A confirm for an id that is not pending is `NoOp(DUPLICATE_FACT)`.
- `Cancel` is also allowed in `AwaitingFunds` while nothing is received (`Rejected(HAS_FUNDS)` otherwise); a
  payment that lands after it is late funds.
- After the outbox drains, every `late_funds` balance is zero (a property test).

## Properties (fast-check, `verification/properties/`)

1. No input throws: every result is `Changed`, `NoOp` or `Rejected`.
2. `Closed` is absorbing.
3. At most one `LedgerSettleHold` per hold.
4. `toSeller + toBuyer + fee` equals what was funded, and every credit ends up assigned (including `LATE_FUNDS`).
5. In `Disputed`, only `DisputeResolved` leads to `Settling`.
6. Duplicating inputs in a sequence does not change the final state.
7. Replaying `deal_events` gives the stored state.
8. Rules: raising KYC never lowers the limit, and `resolvePolicy` is total.

## Open decisions (defaults until a human decides)

`meetupBy` 72 h (Q4). No fee on a full refund (Q5). API amounts are decimal strings (Q9).
