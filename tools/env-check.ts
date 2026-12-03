// `pnpm env:check`: is this checkout ready to run `pnpm check:fast`? Node deps, the CDK CLI,
// pyright and the Python venv. No npm imports: the SessionStart hook loads it before deps exist.
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { venvPython } from "./platform.ts";

export const VENV_FIX = "Run `pnpm py:setup` to create .venv from requirements-dev.txt.";

export function envProblems(root: string, run = spawnSync): string[] {
  const problems: string[] = [];
  if (!existsSync(join(root, "node_modules/.bin/cdk")) || !existsSync(join(root, "node_modules/.bin/pyright"))) {
    problems.push("node_modules lacks the CDK CLI or pyright. Run `pnpm install --frozen-lockfile`.");
  }
  const py = venvPython(root);
  if (!existsSync(py)) return [...problems, `.venv is missing. ${VENV_FIX}`];
  const probe = run(py, ["-c", "import sys, aws_cdk, moto, hypothesis, pytest; assert sys.version_info >= (3, 13)"], {
    encoding: "utf8",
  });
  if (probe.status !== 0) problems.push(`.venv is incomplete or older than Python 3.13. ${VENV_FIX}`);
  return problems;
}

function main(): void {
  const problems = envProblems(process.cwd());
  for (const p of problems) console.error(p);
  if (problems.length > 0) process.exit(1);
  console.log(`env OK: Node ${process.version}, .venv Python 3.13 with CDK, moto, hypothesis`);
}

if (import.meta.main) main();
