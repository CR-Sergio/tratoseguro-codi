// SessionStart hook. In a cloud session: make sure Node deps and the Python venv are installed,
// check that pstack loaded, and announce "ambiente listo" in the task's
// Discord thread. Stdout becomes context. Uses no npm packages, so it still runs and reports
// when the environment's setup script failed and node_modules is missing.
import { execFileSync, spawnSync } from "node:child_process";
import { existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { envProblems } from "../env-check.ts";
import { currentTaskId } from "../task-context.ts";

export function findPstack(pluginRoots: readonly string[]): boolean {
  const walk = (dir: string, depth: number): boolean => {
    if (depth > 4 || !existsSync(dir)) return false;
    if (existsSync(join(dir, "skills/poteto-mode/SKILL.md"))) return true;
    return readdirSync(dir, { withFileTypes: true }).some((d) => d.isDirectory() && walk(join(dir, d.name), depth + 1));
  };
  return pluginRoots.some((r) => walk(r, 0));
}

export type SessionHealth = { depsOk: boolean; depsInstalledNow: boolean; pstack: boolean; pyProblems: readonly string[]; taskId: string | undefined };

export function sessionContext(h: SessionHealth): string[] {
  const lines: string[] = [];
  if (!h.depsOk) lines.push("WARNING: dependencies are missing and `pnpm install --frozen-lockfile` failed. Report BLOCKED: setup failed. Do not start the task.");
  if (h.depsInstalledNow) lines.push("WARNING: the environment setup script did not install dependencies; this hook installed them. Tell the humans to fix the setup script.");
  if (!h.pstack) {
    lines.push(
      "WARNING: pstack was not found on disk at session start (account plugins may still be syncing). Check your skills list: if `pstack:poteto-mode` is there, continue; if it is not, report BLOCKED: pstack missing and do not start the task.",
    );
  }
  for (const p of h.pyProblems) lines.push(`WARNING: ${p} Do this before anything else; \`pnpm check:fast\` cannot pass without it.`);
  if (h.taskId !== undefined) lines.push(`Your task is ${h.taskId}. Read .agents/tasks/${h.taskId}.md.`);
  return lines;
}

// Account plugins are copied in while the session starts, so the first look can miss them.
function waitForPstack(roots: readonly string[], tries = 15): boolean {
  for (let i = 0; i < tries; i++) {
    if (findPstack(roots)) return true;
    spawnSync("sleep", ["1"]);
  }
  return false;
}

function ensureDeps(): { depsOk: boolean; depsInstalledNow: boolean } {
  if (existsSync("node_modules/.modules.yaml")) return { depsOk: true, depsInstalledNow: false };
  const install = "corepack enable >/dev/null 2>&1; COREPACK_ENABLE_DOWNLOAD_PROMPT=0 pnpm install --frozen-lockfile";
  const r = spawnSync("sh", ["-c", install], { stdio: "ignore" });
  return { depsOk: r.status === 0, depsInstalledNow: r.status === 0 };
}

function main(): void {
  if (process.env.CLAUDE_CODE_REMOTE !== "true") return;
  const deps = ensureDeps();
  spawnSync("sh", [".claude/cloud/py.sh"], { stdio: "ignore" });
  const pyProblems = envProblems(process.cwd());
  const pstack = waitForPstack([join(homedir(), ".claude/plugins")]);
  const taskId = currentTaskId();
  for (const line of sessionContext({ ...deps, pstack, pyProblems, taskId })) console.log(line);
  if (taskId !== undefined && deps.depsOk && process.env.DISCORD_WEBHOOK_IMPL !== undefined) {
    const role = taskId.startsWith("B-") ? "fix" : "impl";
    const sha = execFileSync("git", ["rev-parse", "--short", "HEAD"], { encoding: "utf8" }).trim();
    const status = `Ambiente listo · ${sha} · Node ${process.version} · Python ${pyProblems.length === 0 ? "ok" : "FALLÓ"} · pstack ${pstack ? "ok" : "FALTA"}`;
    spawnSync("node", ["tools/notify.ts", "--role", role, "--task", taskId, "--text", status], { stdio: "ignore" });
  }
}

if (import.meta.main) main();
