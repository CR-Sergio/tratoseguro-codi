// PreToolUse hook. Cloud workers may not edit the code that judges their work.
// Exit 2 blocks the tool call and sends stderr back to the agent.
import { execFileSync } from "node:child_process";
import { relative, sep } from "node:path";
import { readFileSync } from "node:fs";

export type GuardInput = {
  toolName: string;
  filePath: string;
  isWorker: boolean;
  existsOnMain: boolean;
};

export type GuardVerdict = { allow: true } | { allow: false; reason: string };

const EDIT_TOOLS = new Set(["Edit", "Write", "MultiEdit", "NotebookEdit"]);

const JUDGE_PREFIXES = [
  ".github/", ".claude/", "tools/", ".agents/", "CLAUDE.md", "AGENTS.md", "package.json", "pnpm-lock.yaml",
  "tsconfig.json", "eslint.config.js", "vitest.config.ts", ".gitignore", ".nvmrc",
  "pyproject.toml", "requirements-dev.txt", "requirements-dev.in", "cdk.json", "design/", "web/tokens.css",
];

export function guard(input: GuardInput): GuardVerdict {
  if (!EDIT_TOOLS.has(input.toolName)) return { allow: true };
  const path = input.filePath;
  if (path.startsWith("../") || path === "..") {
    return { allow: false, reason: `${path} is outside the repository. Work only inside the repo.` };
  }
  if (/(^|\/)\.env(\.|$)/.test(path)) {
    return { allow: false, reason: `${path} holds secrets. Secrets live in the cloud environment settings, never in the repo.` };
  }
  if (!input.isWorker) return { allow: true };
  if (JUDGE_PREFIXES.some((p) => path === p || path.startsWith(p))) {
    return {
      allow: false,
      reason: `${path} is part of the judge (CI, hooks, lint, agent rules). Workers cannot edit it. Stop and report BLOCKED with the change you need; a human makes it in the red zone.`,
    };
  }
  if ((path.endsWith(".test.ts") || /(^|\/)test_\w+\.py$/.test(path) || path.endsWith("/conftest.py")) && input.existsOnMain) {
    return {
      allow: false,
      reason: `${path} is an existing test on main. Do not change it to make your code pass. Add a new test file next to it, or report BLOCKED if the existing test is wrong.`,
    };
  }
  return { allow: true };
}

function existsOnMain(root: string, path: string): boolean {
  try {
    execFileSync("git", ["cat-file", "-e", `origin/main:${path}`], { stdio: "ignore", cwd: root });
    return true;
  } catch {
    return false;
  }
}

function main(): void {
  const raw = JSON.parse(readFileSync(0, "utf8")) as {
    tool_name?: string;
    tool_input?: { file_path?: string; notebook_path?: string };
    cwd?: string;
  };
  const abs = raw.tool_input?.file_path ?? raw.tool_input?.notebook_path;
  if (raw.tool_name === undefined || abs === undefined) return;
  const root = process.env.CLAUDE_PROJECT_DIR ?? execFileSync("git", ["rev-parse", "--show-toplevel"], { encoding: "utf8", cwd: raw.cwd }).trim();
  const path = relative(root, abs).split(sep).join("/"); // the rules use "/", Windows gives "\\"
  const verdict = guard({
    toolName: raw.tool_name,
    filePath: path,
    isWorker: process.env.CLAUDE_CODE_REMOTE === "true" || process.env.TRATOSEGURO_ROLE === "worker",
    existsOnMain: existsOnMain(root, path),
  });
  if (!verdict.allow) {
    process.stderr.write(verdict.reason + "\n");
    process.exit(2);
  }
}

if (import.meta.main) main();
