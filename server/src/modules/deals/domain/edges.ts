import type { EdgeSpec } from "./result-types.ts";

export const TRANSITION_EDGES: readonly EdgeSpec[] = [
  { from: "Draft", input: "Propose", to: "Proposed" },
  { from: "Proposed", input: "Sign", to: "PartiallySigned" },
  { from: "PartiallySigned", input: "Sign", to: "AwaitingFunds" },
  { from: "Proposed", input: "Withdraw", to: "Withdrawn" },
  { from: "PartiallySigned", input: "Withdraw", to: "Withdrawn" },
  { from: "Proposed", input: "TimerFired", to: "Expired" },
  { from: "PartiallySigned", input: "TimerFired", to: "Expired" },
];
