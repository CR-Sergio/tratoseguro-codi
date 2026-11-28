import { execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import { checkContext } from "../check-context-budget.ts";

const scripts = new Set(["check:fast"]);
const exists = (p: string) => p === "tools/check-context-budget.ts";

describe("check-context-budget", () => {
  it("rejects a CLAUDE.md with 81 lines", () => {
    const text = Array.from({ length: 81 }, (_, i) => `line ${String(i)}`).join("\n");
    expect(checkContext([{ path: "CLAUDE.md", text }], scripts, exists)).toEqual([
      expect.stringContaining("81 lines, budget is 80"),
    ]);
  });

  it("accepts 80 lines", () => {
    const text = Array.from({ length: 80 }, () => "x").join("\n");
    expect(checkContext([{ path: "CLAUDE.md", text }], scripts, exists)).toEqual([]);
  });

  it("rejects a command that is not a package script", () => {
    const errors = checkContext([{ path: "CLAUDE.md", text: "Run `pnpm drive j3`." }], scripts, exists);
    expect(errors).toEqual([expect.stringContaining("`pnpm drive`")]);
  });

  it("rejects an enforcer path that does not exist", () => {
    const errors = checkContext([{ path: "CLAUDE.md", text: "| money | `tools/eslint-plugin-ts-rules/no-number-money.ts` |" }], scripts, exists);
    expect(errors).toEqual([expect.stringContaining("does not exist")]);
  });

  it("skips placeholders and globs", () => {
    const text = "`server/src/modules/<name>/index.ts` and `server/**`";
    expect(checkContext([{ path: "CLAUDE.md", text }], scripts, exists)).toEqual([]);
  });

  it("accepts pnpm builtins and path:line pointers", () => {
    const text = "`pnpm install --frozen-lockfile`, `pnpm exec vitest`, `tools/check-context-budget.ts:12`";
    expect(checkContext([{ path: "CLAUDE.md", text }], scripts, exists)).toEqual([]);
  });

  it("passes on this repository", () => {
    expect(() => execFileSync("node", ["tools/check-context-budget.ts"], { stdio: "pipe" })).not.toThrow();
  });
});
