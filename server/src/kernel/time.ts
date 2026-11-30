import { err, ok, type Result } from "./result.ts";
import type { Brand } from "./brand.ts";

export type Instant = Brand<number, "EpochMs">;
export type Hours = Brand<number, "Hours">;
export interface Clock {
  now(): Instant;
}

export type TimeParseError = { kind: "NOT_A_SAFE_NON_NEGATIVE_INTEGER" | "NOT_FINITE_NON_NEGATIVE"; input: number };

const MS_PER_HOUR = 3_600_000;

export function parseInstant(ms: number): Result<Instant, TimeParseError> {
  return Number.isSafeInteger(ms) && ms >= 0 ? ok(ms as Instant) : err({ kind: "NOT_A_SAFE_NON_NEGATIVE_INTEGER", input: ms });
}

export function parseHours(h: number): Result<Hours, TimeParseError> {
  return Number.isFinite(h) && h >= 0 ? ok(h as Hours) : err({ kind: "NOT_FINITE_NON_NEGATIVE", input: h });
}

/** Instant arithmetic lives here so the brand is still built only in the kernel. */
export function addHours(at: Instant, hours: Hours): Instant {
  return Math.round(at + hours * MS_PER_HOUR) as Instant;
}
