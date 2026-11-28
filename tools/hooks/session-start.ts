// SessionStart hook. In a cloud session: start Postgres, export DATABASE_URL, check that pstack
// loaded, and announce "ambiente listo" in the task's Discord thread. Stdout becomes context.
import { execFileSync, spawnSync } from "node:child_process";
import { appendFileSync, existsSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { taskIdFromBranch } from "../../.agents/schema/task-brief.ts";
import { DEFAULT_DATABASE_URL } from "../../server/src/sim/health.ts";

export function findPstack(pluginRoots: readonly string[]): boolean {
  const walk = (dir: string, depth: number): boolean => {
    if (depth > 4 || !existsSync(dir)) return false;
    if (existsSync(join(dir, "skills/poteto-mode/SKILL.md"))) return true;
    return readdirSync(dir, { withFileTypes: true }).some((d) => d.isDirectory() && walk(join(dir, d.name), depth + 1));
  };
  return pluginRoots.some((r) => walk(r, 0));
}

export function sessionContext(pstack: boolean, dbOk: boolean, taskId: string | undefined): string[] {
  const lines: string[] = [];
  if (!pstack) lines.push("WARNING: pstack is NOT loaded in this session. Report BLOCKED: pstack missing. Do not start the task.");
  if (!dbOk) lines.push("WARNING: Postgres did not start. Run `sh .claude/cloud/db.sh` and read its error before anything else.");
  if (taskId !== undefined) lines.push(`Your task is ${taskId}. Read .agents/tasks/${taskId}.md.`);
  return lines;
}

function main(): void {
  if (process.env.CLAUDE_CODE_REMOTE !== "true") return;
  const db = spawnSync("sh", [".claude/cloud/db.sh"], { encoding: "utf8" });
  const envFile = process.env.CLAUDE_ENV_FILE;
  if (envFile !== undefined && process.env.DATABASE_URL === undefined) {
    appendFileSync(envFile, `export DATABASE_URL=${DEFAULT_DATABASE_URL}\n`);
  }
  const pstack = findPstack([join(homedir(), ".claude/plugins")]);
  const branch = execFileSync("git", ["rev-parse", "--abbrev-ref", "HEAD"], { encoding: "utf8" }).trim();
  const taskId = taskIdFromBranch(branch);
  for (const line of sessionContext(pstack, db.status === 0, taskId)) console.log(line);
  if (taskId !== undefined && process.env.DISCORD_WEBHOOK_IMPL !== undefined) {
    const role = taskId.startsWith("B-") ? "fix" : "impl";
    const sha = execFileSync("git", ["rev-parse", "--short", "HEAD"], { encoding: "utf8" }).trim();
    const status = `Ambiente listo · ${sha} · Node ${process.version} · Postgres ${db.status === 0 ? "ok" : "FALLÓ"} · pstack ${pstack ? "ok" : "FALTA"}`;
    spawnSync("node", ["tools/notify.ts", "--role", role, "--task", taskId, "--text", status], { stdio: "ignore" });
  }
}

if (import.meta.main) main();
