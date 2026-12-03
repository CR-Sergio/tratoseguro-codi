// `pnpm receipt <id>`: runs the task's acceptance commands and writes .agents/runs/<id>.json.
// The model never writes the receipt; this script does. For bugs it proves the new test
// fails on the base commit and passes on HEAD. A bug test is vitest (`*.test.ts`) or pytest (`test_*.py`).
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { readBrief, TaskId, type TaskMeta } from "../.agents/schema/task-brief.ts";
import { linkDir, shell, unlinkDir, withPathFirst } from "./platform.ts";

export const MANDATORY_COMMAND = "pnpm check:fast";

export type CommandResult = { cmd: string; exitCode: number; outputSha256: string; log: string };
export type TestCounts = { failed: number; passed: number; suitesNotLoaded: number };
export type BugRun = CommandResult & TestCounts;
export type BugProof = { test: string; base: string; before: BugRun; after: BugRun };
export type Receipt = {
  id: TaskId;
  sha: string;
  branch: string;
  createdAt: string;
  commands: CommandResult[];
  bug?: BugProof;
  ok: boolean;
};

export function isReceiptOk(commands: readonly CommandResult[], bug: BugProof | undefined): boolean {
  const commandsOk = commands.length > 0 && commands.every((c) => c.exitCode === 0);
  if (bug === undefined) return commandsOk;
  return commandsOk && bugProven(bug);
}

export function bugProven(bug: BugProof): boolean {
  const failedForReal = bug.before.exitCode !== 0 && bug.before.failed >= 1 && bug.before.suitesNotLoaded === 0;
  const passesNow = bug.after.exitCode === 0 && bug.after.failed === 0 && bug.after.passed >= 1;
  return failedForReal && passesNow;
}

type VitestJson = { numFailedTests?: number; numPassedTests?: number; testResults?: { assertionResults?: unknown[] }[] };

export function countTests(report: VitestJson | undefined): TestCounts {
  if (report === undefined) return { failed: 0, passed: 0, suitesNotLoaded: 1 };
  const suites = report.testResults ?? [];
  return {
    failed: report.numFailedTests ?? 0,
    passed: report.numPassedTests ?? 0,
    suitesNotLoaded: suites.length === 0 ? 1 : suites.filter((s) => (s.assertionResults ?? []).length === 0).length,
  };
}

// pytest --junitxml: a collection error is an "error", not a failure, so it never counts as proof.
export function countJunit(xml: string | undefined): TestCounts {
  const suite = xml === undefined ? undefined : /<testsuite\b[^>]*>/.exec(xml)?.[0];
  if (suite === undefined) return { failed: 0, passed: 0, suitesNotLoaded: 1 };
  const attr = (name: string): number => Number(new RegExp(`\\b${name}="(\\d+)"`).exec(suite)?.[1] ?? "0");
  const [tests, failures, errors, skipped] = [attr("tests"), attr("failures"), attr("errors"), attr("skipped")];
  return { failed: failures, passed: tests - failures - errors - skipped, suitesNotLoaded: errors > 0 || tests === 0 ? 1 : 0 };
}

export function commandsFor(meta: TaskMeta): string[] {
  return [MANDATORY_COMMAND, ...meta.acceptance.filter((c) => c !== MANDATORY_COMMAND)];
}

const git = (args: string[], cwd?: string): string => execFileSync("git", args, { encoding: "utf8", cwd }).trim();

function run(cmd: string, cwd: string, logPath: string): CommandResult {
  const env = withPathFirst(join(cwd, ".venv", "bin")); // `python3` and `pytest` mean the venv's, on any OS
  const r = spawnSync(shell(), ["-c", cmd], { cwd, env, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  const output = `$ ${cmd}\n${r.stdout}${r.stderr}`;
  mkdirSync(dirname(logPath), { recursive: true });
  writeFileSync(logPath, output);
  return { cmd, exitCode: r.status ?? 1, outputSha256: createHash("sha256").update(output).digest("hex"), log: logPath };
}

function proveBug(meta: Extract<TaskMeta, { kind: "bug" }>, root: string, runDir: string): BugProof {
  const base = git(["merge-base", "HEAD", "origin/main"]);
  const runTest = (cwd: string, name: "fail" | "pass"): BugRun => {
    const out = join(tmpdir(), `receipt-${meta.id}-${name}-${String(Date.now())}`);
    const log = join(runDir, `${name}.log`);
    const outArg = out.replaceAll("\\", "/"); // sh would eat the backslashes of a Windows path
    if (meta.bugTest.endsWith(".py")) {
      const result = run(`.venv/bin/pytest ${meta.bugTest} -p no:cacheprovider --junitxml="${outArg}.xml"`, cwd, log);
      return { ...result, ...countJunit(existsSync(`${out}.xml`) ? readFileSync(`${out}.xml`, "utf8") : undefined) };
    }
    const result = run(`pnpm exec vitest run ${meta.bugTest} --reporter=default --reporter=json --outputFile.json="${outArg}.json"`, cwd, log);
    const report = existsSync(`${out}.json`) ? (JSON.parse(readFileSync(`${out}.json`, "utf8")) as VitestJson) : undefined;
    return { ...result, ...countTests(report) };
  };
  const wt = mkdtempSync(join(tmpdir(), `receipt-${meta.id}-`));
  try {
    git(["worktree", "add", "--detach", wt, base]);
    linkDir(join(root, "node_modules"), join(wt, "node_modules"));
    if (existsSync(join(root, ".venv"))) linkDir(join(root, ".venv"), join(wt, ".venv"));
    mkdirSync(dirname(join(wt, meta.bugTest)), { recursive: true });
    copyFileSync(join(root, meta.bugTest), join(wt, meta.bugTest));
    const before = runTest(wt, "fail");
    const after = runTest(root, "pass");
    return { test: meta.bugTest, base, before, after };
  } finally {
    unlinkDir(join(wt, "node_modules")); // drop the links first so no cleanup can reach the real dirs
    unlinkDir(join(wt, ".venv"));
    spawnSync("git", ["worktree", "remove", "--force", wt]);
    rmSync(wt, { recursive: true, force: true });
  }
}

function main(): void {
  const id = TaskId.parse(process.argv[2]);
  const meta = readBrief(id);
  const root = git(["rev-parse", "--show-toplevel"]);
  const runDir = join(".agents/runs", id);
  if (meta.kind === "bug" && !existsSync(meta.bugTest)) {
    console.error(`bugTest ${meta.bugTest} does not exist. Write the failing test first.`);
    process.exit(1);
  }
  const commands = commandsFor(meta).map((cmd, i) => run(cmd, root, join(runDir, `cmd-${String(i)}.log`)));
  const bug = meta.kind === "bug" ? proveBug(meta, root, runDir) : undefined;
  const receipt: Receipt = {
    id,
    sha: git(["rev-parse", "HEAD"]),
    branch: git(["rev-parse", "--abbrev-ref", "HEAD"]),
    createdAt: new Date().toISOString(),
    commands,
    ...(bug === undefined ? {} : { bug }),
    ok: isReceiptOk(commands, bug),
  };
  writeFileSync(`.agents/runs/${id}.json`, JSON.stringify(receipt, null, 2) + "\n");
  for (const c of commands) console.log(`${c.exitCode === 0 ? "ok  " : "FAIL"} ${c.cmd}`);
  if (bug !== undefined) {
    console.log(`bug test before fix: ${String(bug.before.failed)} failed, ${String(bug.before.suitesNotLoaded)} not loaded (needs >= 1 failed, 0 not loaded)`);
    console.log(`bug test after fix:  ${String(bug.after.passed)} passed, ${String(bug.after.failed)} failed (needs >= 1 passed, 0 failed)`);
  }
  console.log(receipt.ok ? `receipt OK for ${receipt.sha}` : "receipt NOT OK");
  if (!receipt.ok) process.exit(1);
}

if (import.meta.main) main();
