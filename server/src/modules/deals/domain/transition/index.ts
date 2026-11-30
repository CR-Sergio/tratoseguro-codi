import type { DealInput } from "../input.ts";
import type { Deal } from "../state.ts";
import { propose } from "./propose.ts";
import { reject, type Ctx, type Outcome } from "./shared.ts";
import { sign } from "./sign.ts";
import { timerFired } from "./timer.ts";
import { withdraw } from "./withdraw.ts";

/** Pure, total, deterministic. Only the states before money are implemented; the rest reject. */
export function transition(deal: Deal, input: DealInput, ctx: Ctx): Outcome {
  switch (input.kind) {
    case "Propose": return propose(deal, input, ctx);
    case "Sign": return sign(deal, input, ctx);
    case "Withdraw": return withdraw(deal, input, ctx);
    case "TimerFired": return timerFired(deal, input, ctx);
    case "RequestCancel": case "AcceptCancel": case "RegisterShipment": case "ConfirmHandover":
    case "ChargeSettled": case "ShipmentDelivered": case "DisputeOpened": case "DisputeResolved":
    case "PayoutConfirmed": case "PayoutFailed": case "RiskRetryPayout":
      return reject("INVALID_STATE", deal, input);
  }
}
