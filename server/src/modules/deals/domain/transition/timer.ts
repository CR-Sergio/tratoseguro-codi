import { ok } from "../../../../kernel/result.ts";
import type { DealInput } from "../input.ts";
import type { Deal } from "../state.ts";
import { reject, type Ctx, type Outcome } from "./shared.ts";

export function timerFired(deal: Deal, input: Extract<DealInput, { kind: "TimerFired" }>, ctx: Ctx): Outcome {
  switch (input.timer) {
    case "PROPOSAL_EXPIRY":
      return proposalExpiry(deal, ctx);
    case "FUNDING_EXPIRY":
      return reject("INVALID_STATE", deal, input); // funding slice
  }
}

function proposalExpiry(deal: Deal, ctx: Ctx): Outcome {
  const { state } = deal;
  switch (state.kind) {
    case "Proposed":
    case "PartiallySigned":
      if (ctx.now < state.expiresAt) return ok({ kind: "NoOp", why: "STALE_TIMER" });
      return ok({ kind: "Changed", next: { kind: "Expired", at: ctx.now }, event: { kind: "EXPIRED", at: ctx.now }, effects: [] });
    // Both signatures are in: the proposal timer no longer matters.
    case "AwaitingFunds":
      return ok({ kind: "NoOp", why: "STALE_TIMER" });
    case "Draft": case "Expired": case "Withdrawn": case "FundedInPerson": case "FundedCourier":
    case "InTransit": case "Inspecting": case "Disputed": case "Settling": case "SettlementBlocked": case "Closed":
      return reject("INVALID_STATE", deal, { kind: "TimerFired", timer: "PROPOSAL_EXPIRY" });
  }
}
