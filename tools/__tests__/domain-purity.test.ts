import { ESLint } from "eslint";
import tseslint from "typescript-eslint";
import { describe, expect, it } from "vitest";
import { DOMAIN_GLOB, domainPurityRules, PURITY_MESSAGE } from "../eslint-domain-purity.ts";

const eslint = new ESLint({
  overrideConfigFile: true,
  overrideConfig: [{ files: ["**/*.ts"], languageOptions: { parser: tseslint.parser } }, { files: [DOMAIN_GLOB], rules: domainPurityRules }],
});

async function messages(code: string, path = "server/src/modules/deals/domain/transition.ts"): Promise<string[]> {
  const [result] = await eslint.lintText(code, { filePath: path });
  return (result?.messages ?? []).map((m) => m.message);
}

describe("domain/ is pure", () => {
  it.each([
    ["the clock", "export const now = Date.now();"],
    ["new Date", "export const d = new Date();"],
    ["randomness", "export const r = Math.random();"],
    ["the network", "export const p = fetch('https://x');"],
    ["the environment", "export const e = process.env.X;"],
    ["node built-ins", "import { readFileSync } from 'node:fs';"],
    ["the database", "import pg from 'pg';"],
    ["its own store", "import { save } from '../store/deals.ts';"],
  ])("rejects %s with the fix-it message", async (_what, code) => {
    expect((await messages(code)).some((m) => m.endsWith(PURITY_MESSAGE))).toBe(true);
  });

  it("accepts pure code that takes now from ctx", async () => {
    expect(await messages("export const due = (ctx: { now: number }) => ctx.now + 1;")).toEqual([]);
  });

  it("leaves code outside domain/ alone", async () => {
    expect(await messages("export const now = Date.now();", "server/src/modules/deals/app/apply.ts")).toEqual([]);
  });
});
