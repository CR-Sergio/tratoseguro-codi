// `pnpm receipt <id>`: runs the task's acceptance commands and writes .agents/runs/<id>.json.
// The model never writes the receipt; this script does. For bugs it proves the new test
// fails on the base commit and passes on HEAD.
import { execFileSync, spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { readBrief, TaskId, type TaskMeta } from "../.agents/schema/task-brief.ts";

export const MANDATORY_COMMAND = "pnpm check:fast";

export type CommandResult = { cmd: string; exitCode: number; outputSha256: string; log: string };
export type BugProof = { test: string; base: string; before: CommandResult; after: CommandResult };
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
  return commandsOk && bug.before.exitCode !== 0 && bug.after.exitCode === 0;
}

export function commandsFor(meta: TaskMeta): string[] {
  return [MANDATORY_COMMAND, ...meta.acceptance.filter((c) => c !== MANDATORY_COMMAND)];
}

const git = (args: string[], cwd?: string): string => execFileSync("git", args, { encoding: "utf8", cwd }).trim();

function run(cmd: string, cwd: string, logPath: string): CommandResult {
  const r = spawnSync("sh", ["-c", cmd], { cwd, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  const output = `$ ${cmd}\n${r.stdout}${r.stderr}`;
  mkdirSync(dirname(logPath), { recursive: true });
  writeFileSync(logPath, output);
  return { cmd, exitCode: r.status ?? 1, outputSha256: createHash("sha256").update(output).digest("hex"), log: logPath };
}

function proveBug(meta: Extract<TaskMeta, { kind: "bug" }>, root: string, runDir: string): BugProof {
  const base = git(["merge-base", "HEAD", "origin/main"]);
  const testCmd = `pnpm exec vitest run ${meta.bugTest}`;
  const wt = mkdtempSync(join(tmpdir(), `receipt-${meta.id}-`));
  try {
    git(["worktree", "add", "--detach", wt, base]);
    symlinkSync(join(root, "node_modules"), join(wt, "node_modules"));
    mkdirSync(dirname(join(wt, meta.bugTest)), { recursive: true });
    copyFileSync(join(root, meta.bugTest), join(wt, meta.bugTest));
    const before = run(testCmd, wt, join(runDir, "fail.log"));
    const after = run(testCmd, root, join(runDir, "pass.log"));
    return { test: meta.bugTest, base, before, after };
  } finally {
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
    console.log(`bug test before fix: exit ${String(bug.before.exitCode)} (must be non-zero)`);
    console.log(`bug test after fix:  exit ${String(bug.after.exitCode)} (must be 0)`);
  }
  console.log(receipt.ok ? `receipt OK for ${receipt.sha}` : "receipt NOT OK");
  if (!receipt.ok) process.exit(1);
}

if (import.meta.main) main();
