import { execFileSync, spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, resolve } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { linkDir, unlinkDir } from "../platform.ts";
import { bugProven, countJunit } from "../receipt.ts";

const ROOT = resolve(import.meta.dirname, "../..");

describe("countJunit", () => {
  it("counts failures and passes", () => {
    expect(countJunit('<testsuites><testsuite name="pytest" errors="0" failures="1" skipped="0" tests="3">')).toEqual({
      failed: 1,
      passed: 2,
      suitesNotLoaded: 0,
    });
  });

  it("treats a collection error as not loaded, so an import error never proves a bug", () => {
    const counts = countJunit('<testsuite errors="1" failures="0" skipped="0" tests="1">');
    expect(counts.suitesNotLoaded).toBe(1);
    const fake = { cmd: "", exitCode: 1, outputSha256: "", log: "", ...counts };
    expect(bugProven({ test: "t", base: "b", before: fake, after: { ...fake, exitCode: 0, passed: 1, failed: 0 } })).toBe(false);
  });

  it("treats a missing report as not loaded", () => {
    expect(countJunit(undefined).suitesNotLoaded).toBe(1);
  });
});

describe("receipt proves a pytest bug fix on base and HEAD", () => {
  let repo = "";
  const sh = (cmd: string, args: string[]): string => execFileSync(cmd, args, { cwd: repo, encoding: "utf8" });

  beforeAll(() => {
    const dir = mkdtempSync(join(tmpdir(), "py-receipt-"));
    const origin = join(dir, "origin.git");
    repo = join(dir, "work");
    execFileSync("git", ["init", "-q", "--bare", origin]);
    execFileSync("git", ["clone", "-q", origin, repo]);
    sh("git", ["config", "user.email", "t@t"]);
    sh("git", ["config", "user.name", "t"]);
    linkDir(join(ROOT, "node_modules"), join(repo, "node_modules"));
    linkDir(join(ROOT, ".venv"), join(repo, ".venv"));
    mkdirSync(join(repo, "pkg"));
    mkdirSync(join(repo, ".agents/tasks"), { recursive: true });
    writeFileSync(join(repo, ".gitignore"), "node_modules\n.venv\n");
    writeFileSync(join(repo, "package.json"), JSON.stringify({ type: "module", scripts: { "check:fast": "true" } }));
    writeFileSync(join(repo, "pyproject.toml"), '[tool.pytest.ini_options]\npythonpath = ["."]\n');
    writeFileSync(join(repo, "pkg/__init__.py"), "");
    writeFileSync(join(repo, "pkg/add.py"), "def add(a: int, b: int) -> int:\n    return a - b\n");
    sh("git", ["add", "-A"]);
    sh("git", ["commit", "-qm", "base with bug"]);
    sh("git", ["push", "-q", "origin", "HEAD:main"]);
    sh("git", ["fetch", "-q", "origin"]);
    sh("git", ["switch", "-qc", "agent/B-2-add"]);
    writeFileSync(
      join(repo, ".agents/tasks/B-2.md"),
      'Read .agents/worker.md before anything else.\n/pstack:poteto-mode\n\n```json task\n{"id":"B-2","kind":"bug","slug":"add","zone":"green","playbook":"bug-fix","pointers":["pkg/add.py"],"acceptance":[],"bugTest":"pkg/test_add_bug_2.py"}\n```\n',
    );
    writeFileSync(join(repo, "pkg/test_add_bug_2.py"), "from pkg.add import add\n\n\ndef test_adds() -> None:\n    assert add(2, 3) == 5\n");
    writeFileSync(join(repo, "pkg/add.py"), "def add(a: int, b: int) -> int:\n    return a + b\n");
    sh("git", ["add", "-A"]);
    sh("git", ["commit", "-qm", "fix add"]);
  }, 60_000);

  afterAll(() => {
    if (repo === "") return;
    unlinkDir(join(repo, "node_modules")); // the links point at the real dirs; drop them first
    unlinkDir(join(repo, ".venv"));
    rmSync(join(repo, ".."), { recursive: true, force: true });
  });

  it("writes an OK receipt: the new test failed on base and passes on HEAD", () => {
    const r = spawnSync("node", [join(ROOT, "tools/receipt.ts"), "B-2"], { cwd: repo, encoding: "utf8" });
    expect(r.stdout).toContain("receipt OK");
    const receipt = JSON.parse(readFileSync(join(repo, ".agents/runs/B-2.json"), "utf8")) as {
      ok: boolean;
      bug: { before: { failed: number; suitesNotLoaded: number }; after: { passed: number } };
    };
    expect(receipt.bug.before).toMatchObject({ failed: 1, suitesNotLoaded: 0 });
    expect(receipt.bug.after.passed).toBe(1);
    expect(receipt.ok).toBe(true);
  }, 60_000);
});
