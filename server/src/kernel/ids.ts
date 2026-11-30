import { stringParser, type Brand } from "./brand.ts";

export type TenantId = Brand<string, "TenantId">;
export type UserId = Brand<string, "UserId">;
export type DealId = Brand<string, "DealId">;
export type ContractId = Brand<string, "ContractId">;
export type DisputeId = Brand<string, "DisputeId">;
export type ChargeId = Brand<string, "ChargeId">;
export type PayoutId = Brand<string, "PayoutId">;
export type HoldId = Brand<string, "HoldId">;
export type LedgerTxId = Brand<string, "LedgerTxId">;
export type RulesVersionId = Brand<string, "RulesVersionId">;
export type IdempotencyKey = Brand<string, "IdempotencyKey">;

export const parseTenantId = stringParser("TenantId");
export const parseUserId = stringParser("UserId");
export const parseDealId = stringParser("DealId");
export const parseContractId = stringParser("ContractId");
export const parseDisputeId = stringParser("DisputeId");
export const parseChargeId = stringParser("ChargeId");
export const parsePayoutId = stringParser("PayoutId");
export const parseHoldId = stringParser("HoldId");
export const parseLedgerTxId = stringParser("LedgerTxId");
export const parseRulesVersionId = stringParser("RulesVersionId");
export const parseIdempotencyKey = stringParser("IdempotencyKey");
