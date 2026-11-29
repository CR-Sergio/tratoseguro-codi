import { describe, expect, it } from "vitest";
import { mxn } from "./money.ts";

describe("B-1: toDecimalString keeps the sign under one peso", () => {
  it.each([
    [-5n, "-0.05"],
    [-1n, "-0.01"],
    [-99n, "-0.99"],
    [-100n, "-1.00"],
    [-101n, "-1.01"],
  ])("%s → %s", (cents, text) => {
    expect(mxn.toDecimalString(mxn.fromCentavos(cents))).toBe(text);
  });
});
