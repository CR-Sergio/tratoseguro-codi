import type { RulesVersionId } from "../../../kernel/ids.ts";
import type { Hours } from "../../../kernel/time.ts";
import type { Mxn } from "../../../kernel/money.ts";

/** The policy a deal was proposed under. Limits, windows and fees are never literals in code. */
export interface DealPolicy {
  readonly rulesVersionId: RulesVersionId;
  readonly maxDealAmount: Mxn;
  readonly inspectionHoursOptions: readonly Hours[]; // in person [0], courier [24, 48]
  readonly proposalTtl: Hours;
  readonly fundingTtl: Hours;
  readonly shipBy: Hours;
  readonly meetupBy: Hours;
  readonly disputeResponseWithin: Hours;
  // fee, fundingOptions, requiredKyc: added when rules/ is built
}
