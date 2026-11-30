import { ok } from "../../../../kernel/result.ts";
import { addHours } from "../../../../kernel/time.ts";
import type { DealInput } from "../input.ts";
import type { Deal } from "../state.ts";
import { reject, type Ctx, type Outcome } from "./shared.ts";

export function propose(deal: Deal, input: Extract<DealInput, { kind: "Propose" }>, ctx: Ctx): Outcome {
  switch (deal.state.kind) {
    case "Draft": {
      if (ctx.actor.kind !== "PARTY") return reject("ACTOR_NOT_ALLOWED", deal, input);
      const expiresAt = addHours(ctx.now, deal.policy.proposalTtl);
      return ok({
        kind: "Changed",
        next: { kind: "Proposed", termsHash: input.termsHash, expiresAt },
        event: { kind: "PROPOSED", at: ctx.now },
        effects: [{ kind: "ScheduleTimer", timer: "PROPOSAL_EXPIRY", at: expiresAt }],
      });
    }
    case "Proposed": case "PartiallySigned": case "Expired": case "Withdrawn": case "AwaitingFunds":
    case "FundedInPerson": case "FundedCourier": case "InTransit": case "Inspecting": case "Disputed":
    case "Settling": case "SettlementBlocked": case "Closed":
      return reject("INVALID_STATE", deal, input);
  }
}
