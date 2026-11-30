import type { Sha256Hex } from "../../../kernel/sha256.ts";
import type { Instant } from "../../../kernel/time.ts";
import type { InputKind, TimerKind } from "./input.ts";
import type { DealState, StateKind } from "./state.ts";

/** Invented: only the effects this slice emits. */
export type InTxEffect = { kind: "ScheduleTimer"; timer: TimerKind; at: Instant };
export type OutboxEffect = { kind: "RequestSeal"; termsHash: Sha256Hex };
export type Effect = InTxEffect | OutboxEffect;

/** Invented: the fact appended to `deal_events` for each change. */
export type DealEvent = { kind: "PROPOSED" | "SIGNED" | "FUNDING_OPENED" | "WITHDRAWN" | "EXPIRED"; at: Instant };

export type Transition =
  | { kind: "Changed"; next: DealState; event: DealEvent; effects: readonly Effect[] }
  | { kind: "NoOp"; why: "STALE_TIMER" | "DUPLICATE_FACT" };

export type TransitionRejected = {
  reason: "INVALID_STATE" | "ACTOR_NOT_ALLOWED" | "STALE_TERMS_HASH" | "DUPLICATE_SIGNER";
  state: StateKind;
  input: InputKind;
};

export type EdgeSpec = { from: StateKind; input: InputKind; to: StateKind };
