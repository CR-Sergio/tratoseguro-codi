import { mxn } from "../../../../kernel/money.ts";
import { ok } from "../../../../kernel/result.ts";
import { addHours } from "../../../../kernel/time.ts";
import type { DealInput } from "../input.ts";
import type { Deal } from "../state.ts";
import { reject, type Ctx, type Outcome } from "./shared.ts";

export function sign(deal: Deal, input: Extract<DealInput, { kind: "Sign" }>, ctx: Ctx): Outcome {
  const { state } = deal;
  const { signature } = input;
  switch (state.kind) {
    case "Proposed":
    case "PartiallySigned": {
      if (ctx.actor.kind !== "PARTY" || ctx.actor.party !== signature.party) return reject("ACTOR_NOT_ALLOWED", deal, input);
      if (signature.termsHash !== state.termsHash) return reject("STALE_TERMS_HASH", deal, input);
      if (state.kind === "Proposed") {
        return ok({
          kind: "Changed",
          next: { kind: "PartiallySigned", termsHash: state.termsHash, expiresAt: state.expiresAt, first: signature },
          event: { kind: "SIGNED", at: ctx.now },
          effects: [],
        });
      }
      if (state.first.party === signature.party) return ok({ kind: "NoOp", why: "DUPLICATE_FACT" });
      const fundingDeadline = addHours(ctx.now, deal.policy.fundingTtl);
      return ok({
        kind: "Changed",
        next: {
          kind: "AwaitingFunds",
          termsHash: state.termsHash,
          signatures: [state.first, signature],
          due: deal.amount,
          received: mxn.fromCentavos(0n),
          fundingDeadline,
        },
        event: { kind: "FUNDING_OPENED", at: ctx.now },
        effects: [
          { kind: "RequestSeal", termsHash: state.termsHash },
          { kind: "ScheduleTimer", timer: "FUNDING_DEADLINE", at: fundingDeadline },
        ],
      });
    }
    case "Draft": case "Expired": case "Withdrawn": case "AwaitingFunds": case "FundedInPerson":
    case "FundedCourier": case "InTransit": case "Inspecting": case "Disputed": case "Settling":
    case "SettlementBlocked": case "Closed":
      return reject("INVALID_STATE", deal, input);
  }
}
