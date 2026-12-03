import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { execFileSync, spawnSync } from "node:child_process";
import { cpSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { findPstack, sessionContext, type SessionHealth } from "../hooks/session-start.ts";

const healthy: SessionHealth = { depsOk: true, depsInstalledNow: false, pstack: true, pyProblems: [], taskId: undefined };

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
    expect(sessionContext({ ...healthy, pstack: false, taskId: "B-1" })[0]).toContain("if `pstack:poteto-mode` is there, continue");
  });

  it("says nothing extra for a healthy session outside a task", () => {
    expect(sessionContext(healthy)).toEqual([]);
  });

  it("points a worker at its brief", () => {
    expect(sessionContext({ ...healthy, taskId: "F-3" })).toEqual(["Your task is F-3. Read .agents/tasks/F-3.md."]);
  });

  it("tells the agent to stop when dependencies are missing and cannot be installed", () => {
    expect(sessionContext({ ...healthy, depsOk: false })[0]).toContain("BLOCKED: setup failed");
  });

  it("flags a broken setup script even when the hook repaired it", () => {
    expect(sessionContext({ ...healthy, depsInstalledNow: true })[0]).toContain("fix the setup script");
  });

  it("tells the agent how to repair a missing venv", () => {
    expect(sessionContext({ ...healthy, pyProblems: [".venv is missing. Run `pnpm py:setup`."] })[0]).toContain("py:setup");
  });

  it("runs with no node_modules at all, which is when it matters most", () => {
    const dir = mkdtempSync(join(tmpdir(), "no-deps-"));
    for (const p of ["tools/hooks/session-start.ts", "tools/task-context.ts", "tools/env-check.ts", "tools/platform.ts", ".agents/schema/task-brief.ts"]) {
      cpSync(p, join(dir, p));
    }
    execFileSync("git", ["init", "-q", dir]);
    const r = spawnSync("node", ["-e", "import('./tools/hooks/session-start.ts').then((m) => console.log(m.sessionContext({ depsOk: false, depsInstalledNow: false, pstack: true, pyProblems: [], taskId: undefined })[0]))"], { cwd: dir, encoding: "utf8" });
    expect(r.stderr).toBe("");
    expect(r.stdout).toContain("BLOCKED: setup failed");
  });
});
