import { describe, expect, it } from "vitest";
import { parseCategory, parseParty } from "./deal-vocab.ts";
import { parseDealId } from "./ids.ts";
import { parseSha256Hex } from "./sha256.ts";
import { addHours, parseHours, parseInstant } from "./time.ts";

describe("parsers at the edge", () => {
  it("accept valid input and reject the rest with a Result", () => {
    expect(parseDealId("d1")).toEqual({ ok: true, value: "d1" });
    expect(parseDealId("")).toMatchObject({ ok: false, error: { kind: "EMPTY" } });
    expect(parseSha256Hex("a".repeat(64)).ok).toBe(true);
    expect(parseSha256Hex("A".repeat(64)).ok).toBe(false);
    expect(parseSha256Hex("abc").ok).toBe(false);
    expect(parseInstant(1.5).ok).toBe(false);
    expect(parseInstant(-1).ok).toBe(false);
    expect(parseHours(Number.NaN).ok).toBe(false);
    expect(parseParty("BUYER").ok).toBe(true);
    expect(parseParty("buyer").ok).toBe(false);
    expect(parseCategory("TICKETS").ok).toBe(true);
    expect(parseCategory("CARS").ok).toBe(false);
  });
  it("adds hours to an instant", () => {
    const now = parseInstant(1000);
    const h = parseHours(2);
    if (!now.ok || !h.ok) throw new Error("setup");
    expect(addHours(now.value, h.value)).toBe(1000 + 7_200_000);
  });
});
