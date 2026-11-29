import { err, ok, type Result } from "./result.ts";

declare const MxnBrand: unique symbol;
export type Mxn = bigint & { readonly [MxnBrand]: "MXN_CENTAVOS" };

export type MoneyParseError =
  | { kind: "EMPTY" }
  | { kind: "INVALID_FORMAT"; input: string }
  | { kind: "TOO_MANY_DECIMALS"; input: string };

const BPS_SCALE = 10_000n;
const DECIMAL = /^(-?)(0|[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*)(?:\.(\d+))?$/;

function fromCentavos(centavos: bigint): Mxn {
  return centavos as Mxn;
}

function parseDecimal(input: string): Result<Mxn, MoneyParseError> {
  if (input === "") return err({ kind: "EMPTY" });
  const m = DECIMAL.exec(input);
  if (m === null) return err({ kind: "INVALID_FORMAT", input });
  const [, sign = "", whole = "", frac = ""] = m;
  if (frac.length > 2) return err({ kind: "TOO_MANY_DECIMALS", input });
  const centavos = BigInt(whole.replaceAll(",", "")) * 100n + BigInt(frac.padEnd(2, "0"));
  return ok(fromCentavos(sign === "-" ? -centavos : centavos));
}

function assertSafeNonNegativeInt(n: number, what: string): void {
  if (!Number.isSafeInteger(n) || n < 0) throw new RangeError(`${what} must be a safe integer >= 0, got ${String(n)}`);
}

function divRoundHalfUp(numerator: bigint, denominator: bigint): bigint {
  const negative = numerator < 0n;
  const abs = negative ? -numerator : numerator;
  const q = (abs * 2n + denominator) / (denominator * 2n);
  return negative ? -q : q;
}

function applyBps(amount: Mxn, bps: number): Mxn {
  assertSafeNonNegativeInt(bps, "bps");
  return fromCentavos(divRoundHalfUp(amount * BigInt(bps), BPS_SCALE));
}

function allocate(total: Mxn, weights: readonly number[]): readonly Mxn[] {
  if (weights.length === 0) throw new RangeError("weights must not be empty");
  weights.forEach((w) => {
    assertSafeNonNegativeInt(w, "weight");
  });
  const ws = weights.map(BigInt);
  const sum = ws.reduce((a, b) => a + b, 0n);
  if (sum === 0n) throw new RangeError("weights must not all be 0");
  const negative = total < 0n;
  const abs: bigint = negative ? 0n - total : total;
  const parts = ws.map((w) => (abs * w) / sum);
  const remainders = ws.map((w, i) => ({ i, r: (abs * w) % sum }));
  remainders.sort((a, b) => (a.r === b.r ? a.i - b.i : a.r > b.r ? -1 : 1));
  let left = abs - parts.reduce((a, b) => a + b, 0n);
  for (const { i } of remainders) {
    if (left === 0n) break;
    parts[i] = (parts[i] ?? 0n) + 1n;
    left -= 1n;
  }
  return parts.map((p) => fromCentavos(negative ? -p : p));
}

function toDecimalString(amount: Mxn): string {
  const negative = amount < 0n;
  const abs: bigint = negative ? 0n - amount : amount;
  const pesos = abs / 100n;
  const centavos = abs % 100n;
  return `${negative ? "-" : ""}${pesos.toString()}.${centavos.toString().padStart(2, "0")}`;
}

export const mxn = {
  fromCentavos,
  parseDecimal,
  add: (a: Mxn, b: Mxn): Mxn => fromCentavos(a + b),
  sub: (a: Mxn, b: Mxn): Mxn => fromCentavos(a - b),
  applyBps,
  min: (a: Mxn, b: Mxn): Mxn => (a < b ? a : b),
  allocate,
  toDecimalString,
};
