import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const pkg = JSON.parse(readFileSync(new URL("../../package.json", import.meta.url), "utf8")) as {
  scripts: Record<string, string>;
};

describe("CI entry points", () => {
  it("check:fast runs typecheck, lint, context budget, briefs and unit tests", () => {
    expect(pkg.scripts["check:fast"]).toBe("pnpm typecheck && pnpm lint && pnpm context:check && pnpm lint:briefs && pnpm test");
  });

  it("check:full runs check:fast plus integration tests", () => {
    expect(pkg.scripts["check:full"]).toBe("pnpm check:fast && pnpm test:integration");
  });
});
