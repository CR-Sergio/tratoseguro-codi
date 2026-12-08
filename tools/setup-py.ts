// `pnpm py:setup` (the cloud's .claude/cloud/py.sh calls it too): create .venv with Python 3.13
// and install requirements-dev.txt, plus Chromium for drive.py outside CI. Idempotent: both run only when the
// requirements changed.
// On Windows it also links .venv/bin to .venv/Scripts and adds a `python3` shim there, so brief
// commands such as `.venv/bin/pytest x` and `python3 tools/x.py` run the same in Git's sh.
import { spawnSync } from "node:child_process";
import { copyFileSync, existsSync, readFileSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { linkDir, venvPython } from "./platform.ts";

const root = join(import.meta.dirname, "..");
const WIN = process.platform === "win32";
const IS_313 = "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 13) else 1)";
const localPy = join(process.env.LOCALAPPDATA ?? join(homedir(), "AppData", "Local"), "Programs", "Python", "Python313", "python.exe");
const CANDIDATES = WIN ? [[localPy], ["py", "-3.13"], ["python3.13"], ["python"]] : [["python3.13"], ["python3"]];

function must(cmd: string, args: string[]): void {
  const r = spawnSync(cmd, args, { cwd: root, stdio: "inherit" });
  if (r.status !== 0) process.exit(r.status ?? 1);
}

const py = venvPython(root);
if (!existsSync(py)) {
  const base = CANDIDATES.find(([cmd, ...pre]) => spawnSync(cmd ?? "", [...pre, "-c", IS_313], { stdio: "ignore" }).status === 0);
  if (base === undefined) {
    console.error(WIN ? "Python 3.13 not found. Run `winget install -e --id Python.Python.3.13 --scope user`." : "Python 3.13 not found.");
    process.exit(1);
  }
  const [cmd = "", ...pre] = base;
  must(cmd, [...pre, "-m", "venv", ".venv"]);
}
const req = join(root, "requirements-dev.txt");
const stamp = join(root, ".venv", ".installed");
if (!existsSync(stamp) || readFileSync(stamp, "utf8") !== readFileSync(req, "utf8")) {
  must(py, ["-m", "pip", "install", "-q", "--disable-pip-version-check", "-r", req]);
  // Only drive.py needs Chromium. CI never drives the app, and a blocked download must not stop setup.
  if (!process.env.CI) {
    const r = spawnSync(py, ["-m", "playwright", "install", "chromium"], { cwd: root, stdio: "inherit" });
    if (r.status !== 0) console.warn(`Chromium for drive.py is missing. Install it with: ${py} -m playwright install chromium`);
  }
  copyFileSync(req, stamp);
}
if (WIN) {
  if (!existsSync(join(root, ".venv", "bin"))) linkDir(join(root, ".venv", "Scripts"), join(root, ".venv", "bin"));
  writeFileSync(join(root, ".venv", "Scripts", "python3"), '#!/bin/sh\nPYTHONUTF8=1 exec "$(dirname "$0")/python.exe" "$@"\n');
}
console.log(`.venv ready: ${py}`);
