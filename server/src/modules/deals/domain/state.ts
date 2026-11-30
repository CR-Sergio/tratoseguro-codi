import type { DisputeId, DealId, HoldId, PayoutId } from "../../../kernel/ids.ts";
import type { Mxn } from "../../../kernel/money.ts";
import type { Party } from "../../../kernel/deal-vocab.ts";
import type { Sha256Hex } from "../../../kernel/sha256.ts";
import type { Instant } from "../../../kernel/time.ts";
import type { DealPolicy } from "../../rules/index.ts";

export type Signature = { party: Party; termsHash: Sha256Hex; at: Instant };
export type SettlementReason =
  | "HANDOVER_CONFIRMED" | "INSPECTION_LAPSED" | "MUTUAL_CANCEL" | "SHIP_DEADLINE_MISSED"
  | "MEETUP_DEADLINE_MISSED" | "FUNDING_LAPSED_PARTIAL" | "LATE_FUNDS" | "DISPUTE_RULING";
export type Settlement = { toSeller: Mxn; toBuyer: Mxn; fee: Mxn; reason: SettlementReason }; // sum = funded
export type PayoutLeg = { payoutId: PayoutId; to: Party; amount: Mxn };

export type DealState =
  // before money
  | { kind: "Draft" }
  | { kind: "Proposed"; termsHash: Sha256Hex; expiresAt: Instant }
  | { kind: "PartiallySigned"; termsHash: Sha256Hex; expiresAt: Instant; first: Signature }
  | { kind: "Expired"; at: Instant }
  | { kind: "Withdrawn"; by: Party; at: Instant }
  // money coming in
  | { kind: "AwaitingFunds"; termsHash: Sha256Hex; signatures: readonly [Signature, Signature]; due: Mxn; received: Mxn; fundingDeadline: Instant }
  // money held
  | { kind: "FundedInPerson"; holdId: HoldId; funded: Mxn; meetupDeadline: Instant; pendingCancel: Party | null }
  | { kind: "FundedCourier"; holdId: HoldId; funded: Mxn; shipByDeadline: Instant; pendingCancel: Party | null }
  | { kind: "InTransit"; holdId: HoldId; funded: Mxn; shipmentId: string }
  | { kind: "Inspecting"; holdId: HoldId; funded: Mxn; inspectionDeadline: Instant }
  | { kind: "Disputed"; holdId: HoldId; funded: Mxn; disputeId: DisputeId; frozenFrom: "FundedInPerson" | "InTransit" | "Inspecting" }
  // money going out
  | { kind: "Settling"; holdId: HoldId; settlement: Settlement; payouts: readonly PayoutLeg[] }
  | { kind: "SettlementBlocked"; holdId: HoldId; settlement: Settlement; failed: PayoutLeg; reason: string }
  | { kind: "Closed"; settlement: Settlement; closedAt: Instant };

export type StateKind = DealState["kind"];

/** Invented: the deal as `transition` sees it. `amount` is what the buyer owes; `policy` is frozen at creation. */
export interface Deal {
  readonly id: DealId;
  readonly amount: Mxn;
  readonly policy: DealPolicy;
  readonly state: DealState;
}

/** Invented: who caused the input. `SYSTEM` is timers and bank facts. */
export type Actor = { kind: "PARTY"; party: Party } | { kind: "SYSTEM" };
