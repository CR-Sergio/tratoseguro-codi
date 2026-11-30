import type { ChargeId, DisputeId, PayoutId } from "../../../kernel/ids.ts";
import type { Mxn } from "../../../kernel/money.ts";
import type { Sha256Hex } from "../../../kernel/sha256.ts";
import type { Instant } from "../../../kernel/time.ts";
import type { Signature } from "./state.ts";

/** Invented: the timers this slice schedules. */
export type TimerKind = "PROPOSAL_EXPIRY" | "FUNDING_DEADLINE";
/** Invented placeholders, widened when the handover slice is built. */
export type HandoverProof = { tokenHash: Sha256Hex };
export type Ruling = "RELEASE_TO_SELLER" | "REFUND_BUYER" | "SPLIT";

export type DealInput =
  | { kind: "Propose"; termsHash: Sha256Hex } // the edge hashes the terms; domain cannot hash
  | { kind: "Sign"; signature: Signature }
  | { kind: "Withdraw" }
  | { kind: "RequestCancel" }
  | { kind: "AcceptCancel" }
  | { kind: "RegisterShipment"; shipmentId: string }
  | { kind: "ConfirmHandover"; proof: HandoverProof }
  | { kind: "ChargeSettled"; chargeId: ChargeId; amount: Mxn }
  | { kind: "ShipmentDelivered"; shipmentId: string; at: Instant }
  | { kind: "DisputeOpened"; disputeId: DisputeId }
  | { kind: "DisputeResolved"; disputeId: DisputeId; ruling: Ruling }
  | { kind: "PayoutConfirmed"; payoutId: PayoutId }
  | { kind: "PayoutFailed"; payoutId: PayoutId; reason: string }
  | { kind: "RiskRetryPayout"; payoutId: PayoutId }
  | { kind: "TimerFired"; timer: TimerKind }; // carries no deadline: compared against the current state

export type InputKind = DealInput["kind"];
