// G-7: a hook whose script is missing blocks nothing, so prove each hook really blocks.
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { decideStop } from "../hooks/check-receipt.ts";
import { linkDir, unlinkDir } from "../platform.ts";
import { bugProven, countTests, type BugRun } from "../receipt.ts";
import { taskIdFromChangedFiles } from "../task-context.ts";

const ROOT = process.cwd();
const SHA = "a".repeat(40);

describe("decideStop", () => {
  const base = { taskId: "B-1", dirty: false, workSha: SHA, receipt: { sha: SHA, ok: true } };
  it("lets a session that is not on a task branch stop", () => {
    expect(decideStop({ ...base, taskId: undefined, receipt: undefined }).stop).toBe(true);
  });
  it("blocks without a receipt, with a stale one, a failing one, or uncommitted work", () => {
    expect(decideStop({ ...base, receipt: undefined }).stop).toBe(false);
    expect(decideStop({ ...base, receipt: { sha: "b".repeat(40), ok: true } }).stop).toBe(false);
    expect(decideStop({ ...base, receipt: { sha: SHA, ok: false } }).stop).toBe(false);
    expect(decideStop({ ...base, dirty: true }).stop).toBe(false);
  });
  it("lets the worker stop with an OK receipt for its work", () => {
    expect(decideStop(base).stop).toBe(true);
  });
});

describe("bug proof", () => {
  const run = (over: Partial<BugRun>): BugRun => ({ cmd: "", exitCode: 0, outputSha256: "", log: "", failed: 0, passed: 1, suitesNotLoaded: 0, ...over });
  it("rejects a 'failure' that is only a load error, like a missing import", () => {
    const loadError = countTests({ numFailedTests: 0, testResults: [{ assertionResults: [] }] });
    expect(bugProven({ test: "t", base: "b", before: run({ exitCode: 1, ...loadError }), after: run({}) })).toBe(false);
  });
  it("accepts a real failing assertion that passes after the fix", () => {
    expect(bugProven({ test: "t", base: "b", before: run({ exitCode: 1, failed: 1, passed: 0 }), after: run({}) })).toBe(true);
  });
  it("rejects an 'after' run with no passing test", () => {
    expect(bugProven({ test: "t", base: "b", before: run({ exitCode: 1, failed: 1 }), after: run({ passed: 0 }) })).toBe(false);
  });
});

describe("task id", () => {
  it("comes from the one brief a branch adds", () => {
    expect(taskIdFromChangedFiles([".agents/tasks/B-3.md", "src/x.ts"])).toBe("B-3");
    expect(taskIdFromChangedFiles([".agents/tasks/B-3.md", ".agents/tasks/F-1.md"])).toBeUndefined();
  });
});

describe("settings.json hooks point at scripts that exist", () => {
  const settings = JSON.parse(readFileSync(join(ROOT, ".claude/settings.json"), "utf8")) as {
    hooks: Record<string, { hooks: { command: string }[] }[]>;
  };
  const commands = Object.values(settings.hooks).flat().flatMap((m) => m.hooks.map((h) => h.command));
  it.each(commands)("%s", (command) => {
    const script = /\$CLAUDE_PROJECT_DIR\/([^"]+)"/.exec(command)?.[1];
    expect(script).toBeDefined();
    expect(existsSync(join(ROOT, script ?? ""))).toBe(true);
  });
  it("registers check-receipt on Stop and SubagentStop", () => {
    for (const event of ["Stop", "SubagentStop"]) {
      expect(JSON.stringify(settings.hooks[event])).toContain("tools/hooks/check-receipt.ts");
    }
  });
});

describe("end to end in a scratch repo: bug receipt and the Stop hook", () => {
  let repo = "";
  const sh = (cmd: string, args: string[]) => execFileSync(cmd, args, { cwd: repo, encoding: "utf8" });
  const hook = () =>
    spawnSync("node", [join(ROOT, "tools/hooks/check-receipt.ts")], {
      cwd: repo,
      input: JSON.stringify({ session_id: `t-${String(Date.now())}` }),
      env: { ...process.env, TRATOSEGURO_ROLE: "worker", CLAUDE_CODE_REMOTE: "" },
      encoding: "utf8",
    });

  beforeAll(() => {
    const dir = mkdtempSync(join(tmpdir(), "g7-"));
    const origin = join(dir, "origin.git");
    repo = join(dir, "work");
    execFileSync("git", ["init", "-q", "--bare", origin]);
    execFileSync("git", ["clone", "-q", origin, repo]);
    sh("git", ["config", "user.email", "t@t"]);
    sh("git", ["config", "user.name", "t"]);
    linkDir(join(ROOT, "node_modules"), join(repo, "node_modules"));
    mkdirSync(join(repo, "src"));
    mkdirSync(join(repo, ".agents/tasks"), { recursive: true });
    writeFileSync(join(repo, ".gitignore"), "node_modules\n");
    writeFileSync(join(repo, "package.json"), JSON.stringify({ type: "module", scripts: { "check:fast": "true" } }));
    writeFileSync(join(repo, "src/add.ts"), "export const add = (a: number, b: number) => a - b;\n");
    sh("git", ["add", "-A"]);
    sh("git", ["commit", "-qm", "base with bug"]);
    sh("git", ["push", "-q", "origin", "HEAD:main"]);
    sh("git", ["fetch", "-q", "origin"]);
    sh("git", ["switch", "-qc", "agent/B-1-add"]);
    writeFileSync(
      join(repo, ".agents/tasks/B-1.md"),
      'Read .agents/worker.md before anything else.\n/pstack:poteto-mode\n\n```json task\n{"id":"B-1","kind":"bug","slug":"add","zone":"green","playbook":"bug-fix","pointers":["src/add.ts"],"acceptance":[],"bugTest":"src/add.bug-1.test.ts"}\n```\n',
    );
    writeFileSync(
      join(repo, "src/add.bug-1.test.ts"),
      'import { expect, it } from "vitest";\nimport { add } from "./add.ts";\nit("adds", () => { expect(add(2, 3)).toBe(5); });\n',
    );
    writeFileSync(join(repo, "src/add.ts"), "export const add = (a: number, b: number) => a + b;\n");
    sh("git", ["add", "-A"]);
    sh("git", ["commit", "-qm", "fix add"]);
  }, 60_000);

  afterAll(() => {
    if (repo === "") return;
    unlinkDir(join(repo, "node_modules")); // the links point at the real dirs; drop them first
    rmSync(join(repo, ".."), { recursive: true, force: true });
  });

  it("blocks the worker from stopping before a receipt exists", () => {
    const r = hook();
    expect(r.status).toBe(2);
    expect(r.stderr).toContain("No receipt");
  });

  it("writes a receipt proving the test failed on base and passes on HEAD", () => {
    const r = spawnSync("node", [join(ROOT, "tools/receipt.ts"), "B-1"], { cwd: repo, encoding: "utf8" });
    expect(r.status).toBe(0);
    const receipt = JSON.parse(readFileSync(join(repo, ".agents/runs/B-1.json"), "utf8")) as {
      ok: boolean;
      bug: { before: { exitCode: number; failed: number }; after: { exitCode: number } };
    };
    expect(receipt.bug.before.exitCode).not.toBe(0);
    expect(receipt.bug.before.failed).toBe(1);
    expect(receipt.bug.after.exitCode).toBe(0);
    expect(receipt.ok).toBe(true);
  }, 60_000);

  it("lets the worker stop once the receipt is committed", () => {
    sh("git", ["add", ".agents/runs"]);
    sh("git", ["commit", "-qm", "receipt"]);
    expect(hook().status).toBe(0);
  });

  it("blocks again when new work lands after the receipt", () => {
    writeFileSync(join(repo, "src/add.ts"), "export const add = (a: number, b: number) => b + a;\n");
    sh("git", ["commit", "-qam", "more work"]);
    const r = hook();
    expect(r.status).toBe(2);
    expect(r.stderr).toContain("Receipt is for");
  });

  it("still finds the task after the worker switches to another branch", () => {
    sh("git", ["switch", "-qc", "wip"]);
    expect(hook().status).toBe(2);
  });
});
