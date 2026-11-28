import { describe, expect, expectTypeOf, it } from "vitest";
import { mxn, type Mxn } from "./money.ts";

const c = (n: bigint): Mxn => mxn.fromCentavos(n);

describe("Mxn brand", () => {
  it("does not accept plain bigint or number", () => {
    expectTypeOf<bigint>().not.toExtend<Mxn>();
    expectTypeOf<number>().not.toExtend<Mxn>();
  });
});

describe("add, sub, min", () => {
  it("is exact above 2^53", () => {
    expect(mxn.add(c(2n ** 60n), c(1n))).toBe(2n ** 60n + 1n);
  });
  it("goes negative below zero", () => {
    expect(mxn.sub(c(100n), c(250n))).toBe(-150n);
  });
  it("picks the smaller amount", () => {
    expect(mxn.min(c(-3n), c(2n))).toBe(-3n);
  });
});

describe("toDecimalString", () => {
  it.each([
    [0n, "0.00"], [5n, "0.05"], [100n, "1.00"], [123450n, "1234.50"], [-100n, "-1.00"], [-12345n, "-123.45"],
    [10n ** 20n, "1000000000000000000.00"],
  ])("%s → %s", (cents, text) => {
    expect(mxn.toDecimalString(c(cents))).toBe(text);
  });
});

describe("parseDecimal", () => {
  it.each([
    ["0", 0n], ["1", 100n], ["1234.5", 123450n], ["1234.50", 123450n], ["1,234.50", 123450n], ["1,234", 123400n],
    ["-1", -100n], ["-0.01", -1n], ["0.01", 1n], ["1234567890123456789.99", 123456789012345678999n],
  ])("%s → %s centavos", (text, cents) => {
    expect(mxn.parseDecimal(text)).toEqual({ ok: true, value: cents });
  });

  it.each(["1e3", " 1", "1 ", "1.", ".5", "+1", "007", "1,23", "12,34.50", ",100", "1.000,50", "abc", "NaN", "0x10", "1_000", "--1", "-"])(
    "rejects %j",
    (text) => {
      expect(mxn.parseDecimal(text)).toEqual({ ok: false, error: { kind: "INVALID_FORMAT", input: text } });
    },
  );

  it("names empty input and extra decimals", () => {
    expect(mxn.parseDecimal("")).toEqual({ ok: false, error: { kind: "EMPTY" } });
    expect(mxn.parseDecimal("1.234")).toEqual({ ok: false, error: { kind: "TOO_MANY_DECIMALS", input: "1.234" } });
  });
});

describe("applyBps (half up, away from zero)", () => {
  it.each([
    [100n, 1600, 16n], [12345n, 1600, 1975n], [800000n, 100, 8000n], [5n, 0, 0n], [5n, 10000, 5n],
    [1n, 5000, 1n], [1n, 4999, 0n], [5n, 5000, 3n], [-1n, 5000, -1n], [-5n, 5000, -3n], [-1n, 4999, 0n],
  ])("%s × %s bps → %s", (cents, bps, out) => {
    expect(mxn.applyBps(c(cents), bps)).toBe(out);
  });
  it.each([-1, 0.5, Number.NaN, Number.POSITIVE_INFINITY, 2 ** 53])("rejects bps %s", (bps) => {
    expect(() => mxn.applyBps(c(1n), bps)).toThrow(RangeError);
  });
});

describe("allocate (largest remainder, ties to the lower index)", () => {
  it.each([
    [10000n, [60, 40], [6000n, 4000n]], [3n, [60, 40], [2n, 1n]], [1n, [1, 1], [1n, 0n]], [100n, [1, 1, 1], [34n, 33n, 33n]],
    [1n, [1, 2], [0n, 1n]], [0n, [1, 2], [0n, 0n]], [-100n, [1, 1, 1], [-34n, -33n, -33n]], [5n, [0, 1], [0n, 5n]], [7n, [3], [7n]],
  ] as const)("%s over %s → %s", (total, weights, parts) => {
    expect(mxn.allocate(c(total), weights)).toEqual(parts);
  });
  it.each([[[]], [[0, 0]], [[-1, 2]], [[0.5, 1]], [[Number.NaN]], [[2 ** 53]]])("rejects weights %j", (weights) => {
    expect(() => mxn.allocate(c(10n), weights)).toThrow(RangeError);
  });
});
