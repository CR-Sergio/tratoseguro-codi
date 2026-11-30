import { err, ok, type Result } from "./result.ts";

export const CATEGORIES = ["ELECTRONICS", "TICKETS", "MOBILITY", "INSTRUMENTS", "GENERAL"] as const;
export type Category = (typeof CATEGORIES)[number];
export const PARTIES = ["BUYER", "SELLER"] as const;
export type Party = (typeof PARTIES)[number];
export const DELIVERY_MODES = ["IN_PERSON_QR", "COURIER_TRACKED"] as const;
export type DeliveryMode = (typeof DELIVERY_MODES)[number];

export type VocabParseError = { kind: "NOT_ONE_OF"; what: string; input: string };

function literalParser<const T extends readonly string[]>(what: string, allowed: T) {
  return (input: string): Result<T[number], VocabParseError> => {
    const hit = allowed.find((a) => a === input);
    return hit === undefined ? err({ kind: "NOT_ONE_OF", what, input }) : ok(hit);
  };
}

export const parseCategory = literalParser("Category", CATEGORIES);
export const parseParty = literalParser("Party", PARTIES);
export const parseDeliveryMode = literalParser("DeliveryMode", DELIVERY_MODES);
