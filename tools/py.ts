// `node tools/py.ts <script> [args]`: run a Python script under the repo's .venv on any OS.
// package.json and cdk.json call Python through this, because Windows has no working `python3`.
// PYTHONUTF8=1 makes open() read UTF-8 on Windows too (the default there is cp1252).
import { spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { join } from "node:path";
import { VENV_FIX } from "./env-check.ts";
import { venvPython } from "./platform.ts";

const py = venvPython(join(import.meta.dirname, ".."));
if (!existsSync(py)) {
  console.error(`.venv is missing. ${VENV_FIX}`);
  process.exit(1);
}
const r = spawnSync(py, process.argv.slice(2), { stdio: "inherit", env: { ...process.env, PYTHONUTF8: "1" } });
process.exit(r.status ?? 1);
