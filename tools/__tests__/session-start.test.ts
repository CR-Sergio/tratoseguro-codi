import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { findPstack, sessionContext } from "../hooks/session-start.ts";

describe("session-start", () => {
  it("finds pstack wherever the plugin cache puts it", () => {
    const root = mkdtempSync(join(tmpdir(), "plugins-"));
    expect(findPstack([root])).toBe(false);
    const skill = join(root, "cache/pstack-claude/pstack/0.9.160/skills/poteto-mode");
    mkdirSync(skill, { recursive: true });
    writeFileSync(join(skill, "SKILL.md"), "x");
    expect(findPstack([root])).toBe(true);
  });

  it("tells the agent to stop when pstack is missing", () => {
    expect(sessionContext(false, true, "B-1")[0]).toContain("BLOCKED: pstack missing");
  });

  it("says nothing extra for a healthy session outside a task", () => {
    expect(sessionContext(true, true, undefined)).toEqual([]);
  });

  it("points a worker at its brief", () => {
    expect(sessionContext(true, true, "F-3")).toEqual(["Your task is F-3. Read .agents/tasks/F-3.md."]);
  });
});
