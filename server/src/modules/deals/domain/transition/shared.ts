import { err, type Result } from "../../../../kernel/result.ts";
import type { Instant } from "../../../../kernel/time.ts";
import type { DealInput } from "../input.ts";
import type { TransitionRejected, Transition } from "../result-types.ts";
import type { Actor, Deal } from "../state.ts";

export type Ctx = { now: Instant; actor: Actor };
export type Outcome = Result<Transition, TransitionRejected>;

export const reject = (reason: TransitionRejected["reason"], deal: Deal, input: DealInput): Outcome =>
  err({ reason, state: deal.state.kind, input: input.kind });
