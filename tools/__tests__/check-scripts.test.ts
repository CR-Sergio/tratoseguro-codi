import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as {
  scripts: Record<string, string>;
};

describe("CI entry points", () => {
  it("check:fast runs the TS harness checks, then the Python product checks", () => {
    expect(pkg.scripts["check:fast"]).toBe("pnpm typecheck && pnpm lint && pnpm context:check && pnpm lint:briefs && pnpm test && pnpm py:check");
  });

  it("py:check is the one Python runner (lint, types, purity, pytest, synth, bounty audit)", () => {
    expect(pkg.scripts["py:check"]).toBe("node tools/py.ts tools/check_py.py");
  });

  it("check:full adds the long property run and the negative controls", () => {
    expect(pkg.scripts["check:full"]).toBe("pnpm check:fast && pnpm py:full");
    expect(pkg.scripts["py:full"]).toBe("node tools/py.ts tools/check_py.py --full");
  });
});
