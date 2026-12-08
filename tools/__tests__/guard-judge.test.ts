import { execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import { guard } from "../hooks/guard-judge.ts";

const worker = { toolName: "Edit", isWorker: true, existsOnMain: false };

describe("guard-judge", () => {
  it("blocks a cloud worker from editing CI, hooks, lint or agent rules", () => {
    for (const filePath of [
      ".github/workflows/ci.yml", ".claude/settings.json", "tools/check-context-budget.ts", "CLAUDE.md",
      ".agents/runs/B-1.json", ".agents/tasks/B-1.md", "package.json", "eslint.config.js", "vitest.config.ts", "tsconfig.json",
      "pyproject.toml", "requirements-dev.txt", "requirements-dev.in", "cdk.json", "tools/domain_purity.py",
      "design/tokens.json", "design/README.md", "web/tokens.css",
    ]) {
      expect(guard({ ...worker, filePath }).allow).toBe(false);
    }
  });

  it("blocks a worker from changing a test that already exists on main", () => {
    expect(guard({ ...worker, filePath: "server/src/kernel/money.test.ts", existsOnMain: true }).allow).toBe(false);
    expect(guard({ ...worker, filePath: "backend/tests/test_slice.py", existsOnMain: true }).allow).toBe(false);
    expect(guard({ ...worker, filePath: "backend/tests/conftest.py", existsOnMain: true }).allow).toBe(false);
  });

  it("lets a worker add a new test and edit product code", () => {
    expect(guard({ ...worker, filePath: "server/src/kernel/money.bug-12.test.ts" }).allow).toBe(true);
    expect(guard({ ...worker, filePath: "server/src/kernel/money.ts" }).allow).toBe(true);
    expect(guard({ ...worker, filePath: "backend/tests/test_late_funds.py" }).allow).toBe(true);
    expect(guard({ ...worker, filePath: "backend/trato/domain/transition.py" }).allow).toBe(true);
  });

  it("lets a local human session edit the judge", () => {
    expect(guard({ ...worker, isWorker: false, filePath: ".github/workflows/ci.yml" }).allow).toBe(true);
  });

  it("blocks .env files for everyone", () => {
    expect(guard({ ...worker, isWorker: false, filePath: ".env.local" }).allow).toBe(false);
  });

  it("ignores tools that do not write files", () => {
    expect(guard({ ...worker, toolName: "Read", filePath: ".github/workflows/ci.yml" }).allow).toBe(true);
  });

  it("blocks paths outside the repository", () => {
    expect(guard({ ...worker, filePath: "../elsewhere/x.ts" }).allow).toBe(false);
  });

  it("resolves paths from the repo root even when the session cwd is a subdirectory", () => {
    const input = JSON.stringify({ tool_name: "Write", tool_input: { file_path: `${process.cwd()}/tools/receipt.ts` }, cwd: `${process.cwd()}/server` });
    let status = 0;
    try {
      execFileSync("node", ["tools/hooks/guard-judge.ts"], { input, env: { ...process.env, CLAUDE_CODE_REMOTE: "true", CLAUDE_PROJECT_DIR: "" }, stdio: "pipe" });
    } catch (e) {
      status = (e as { status: number }).status;
    }
    expect(status).toBe(2);
  });

  it("exits 2 with the reason when run as a hook in a cloud session", () => {
    const input = JSON.stringify({ tool_name: "Write", tool_input: { file_path: `${process.cwd()}/.github/x.yml` }, cwd: process.cwd() });
    let status = 0;
    let stderr = "";
    try {
      execFileSync("node", ["tools/hooks/guard-judge.ts"], { input, env: { ...process.env, CLAUDE_CODE_REMOTE: "true" }, stdio: "pipe" });
    } catch (e) {
      const err = e as { status: number; stderr: Buffer };
      status = err.status;
      stderr = err.stderr.toString();
    }
    expect(status).toBe(2);
    expect(stderr).toContain("part of the judge");
  });
});
