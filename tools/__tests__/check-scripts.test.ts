import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as {
  scripts: Record<string, string>;
};

describe("CI entry points", () => {
  it("check:fast runs the TS harness checks, then the Python product checks", () => {
    expect(pkg.scripts["check:fast"]).toBe("pnpm typecheck && pnpm lint && pnpm context:check && pnpm lint:briefs && pnpm test && pnpm py:check");
  });

  it("py:check lints, type-checks, proves domain purity, tests, synthesizes and audits the bounty stack", () => {
    expect(pkg.scripts["py:check"]).toBe("pnpm py:lint && pnpm py:types && pnpm py:domain && pnpm py:test && pnpm synth && pnpm py:bounty");
  });

  it("check:full adds the long property run and the negative controls", () => {
    expect(pkg.scripts["check:full"]).toBe("pnpm check:fast && pnpm py:slow && pnpm py:controls");
  });
});
