import { RuleTester } from "eslint";
import { ESLint } from "eslint";
import tseslint from "typescript-eslint";
import { describe, expect, it } from "vitest";
import { isMoneyName } from "../rules/money-names.ts";
import { MESSAGE, noNumberMoney } from "../rules/no-number-money.ts";
import plugin from "../index.ts";

RuleTester.describe = describe;
RuleTester.it = it;

const tester = new RuleTester({ languageOptions: { parser: tseslint.parser } });
const err = { message: MESSAGE };

describe("money names", () => {
  it.each([
    ["amount", true], ["AMOUNT_DUE", true], ["amountDue", true], ["maxDealAmount", true],
    ["price_centavos", true], ["fees", true], ["feeTotal", true], ["monto", true],
    ["dueAt", false], ["feeBps", false], ["totalCount", false], ["chargeId", false],
    ["balanceId", false], ["receivedAt", false], ["inspectionHours", false], ["feeRate", false],
    ["total", false], ["due", false], ["timeoutDue", false], ["subtotal", false],
  ])("%s → %s", (name, expected) => {
    expect(isMoneyName(name)).toBe(expected);
  });
});

tester.run("no-number-money", noNumberMoney as never, {
  valid: [
    "declare const amount: Mxn;",
    "const amount = 800000n;",
    "function f(feeBps: number) { return feeBps; }",
    "const totalCount = 3; const chargeId = 'c1';",
    "const inspectionHours: number = 72; const dueAt = Date.now();",
    "const price = '1234.50';",
    "const schema = z.object({ amount: z.string() });",
    "const half = ratio * 0.5;",
    "interface Row { amount_centavos: bigint }",
    "declare const maxDealAmount: Mxn;",
    "const amount = mxn.add(a, b);",
    "const page = { total: 3 }; let total = 0; interface Page { total: number }",
    "const timeoutDue = Math.round(1.5);",
  ],
  invalid: [
    { code: "function pay(amount: number) {}", errors: [err] },
    { code: "interface Deal { amount: number | null }", errors: [err] },
    { code: "class Deal { price: number = 0 }", errors: [err] },
    { code: "function totalFee(): number { return 1; }", errors: [err] },
    { code: "const maxDealAmount = 8000;", errors: [err] },
    { code: "const deal = { amount: 8000 };", errors: [err] },
    { code: "const amount = Number(input);", errors: [err] },
    { code: "const x = parseFloat(body.amount);", errors: [err] },
    { code: "const withTax = price * 1.16;", errors: [err] },
    { code: "const label = deal.amount.toFixed(2);", errors: [err] },
    { code: "const schema = z.object({ amount: z.number().max(8000) });", errors: [err] },
    { code: "let amounts: readonly number[] = [];", errors: [err] },
    { code: "type Price = number;", errors: [err] },
    { code: "balance += 100;", errors: [err] },
    { code: "interface Charge { amountDue: number }", errors: [err] },
  ],
});

describe("G0: the rule is what catches the SRS mistake", () => {
  const violation = "export interface CreateDeal { amount: number }\nexport const withTax = (price: bigint) => Number(price) * 1.16;\n";
  const lint = async (on: boolean) => {
    const eslint = new ESLint({
      overrideConfigFile: true,
      overrideConfig: [
        {
          files: ["**/*.ts"],
          languageOptions: { parser: tseslint.parser },
          plugins: { "ts-rules": plugin as never },
          rules: { "ts-rules/no-number-money": on ? "error" : "off" },
        },
      ],
    });
    const [result] = await eslint.lintText(violation, { filePath: "violation.ts" });
    return result?.messages ?? [];
  };

  it("reports the SRS `amount: number` and the float tax multiplier with the fix-it message", async () => {
    const messages = await lint(true);
    expect(messages.map((m) => m.line)).toEqual([1, 2]);
    expect(messages.every((m) => m.message === MESSAGE)).toBe(true);
  });

  it("finds nothing with only this rule turned off", async () => {
    expect(await lint(false)).toEqual([]);
  });
});
