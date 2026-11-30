import { ok } from "../../../../kernel/result.ts";
import type { DealInput } from "../input.ts";
import type { Deal } from "../state.ts";
import { reject, type Ctx, type Outcome } from "./shared.ts";

export function withdraw(deal: Deal, input: Extract<DealInput, { kind: "Withdraw" }>, ctx: Ctx): Outcome {
  switch (deal.state.kind) {
    case "Proposed":
    case "PartiallySigned": {
      if (ctx.actor.kind !== "PARTY") return reject("ACTOR_NOT_ALLOWED", deal, input);
      return ok({
        kind: "Changed",
        next: { kind: "Withdrawn", by: ctx.actor.party, at: ctx.now },
        event: { kind: "WITHDRAWN", at: ctx.now },
        effects: [],
      });
    }
    case "Draft": case "Expired": case "Withdrawn": case "AwaitingFunds": case "FundedInPerson":
    case "FundedCourier": case "InTransit": case "Inspecting": case "Disputed": case "Settling":
    case "SettlementBlocked": case "Closed":
      return reject("INVALID_STATE", deal, input);
  }
}
