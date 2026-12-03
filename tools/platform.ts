// What differs between the cloud (Linux) and the PM's Windows PC. No npm imports: env-check and
// the SessionStart hook load it before dependencies exist.
import { execFileSync } from "node:child_process";
import { existsSync, rmdirSync, symlinkSync, unlinkSync } from "node:fs";
import { delimiter, join } from "node:path";

const WIN = process.platform === "win32";

/** The venv interpreter: `.venv/bin/python`, or `.venv\Scripts\python.exe` on Windows. */
export function venvPython(root: string): string {
  return WIN ? join(root, ".venv", "Scripts", "python.exe") : join(root, ".venv", "bin", "python");
}

/** POSIX sh. Windows has none on PATH, so use the one Git for Windows ships in `<git>\bin`. */
export function shell(): string {
  if (!WIN) return "sh";
  const gitCore = execFileSync("git", ["--exec-path"], { encoding: "utf8" }).trim(); // <git>/mingw64/libexec/git-core
  const sh = join(gitCore, "..", "..", "..", "bin", "sh.exe");
  if (!existsSync(sh)) throw new Error(`No sh.exe at ${sh}. Install Git for Windows.`);
  return sh;
}

/** Link a directory. A junction on Windows: it needs neither admin nor Developer Mode. */
export function linkDir(target: string, path: string): void {
  symlinkSync(target, path, WIN ? "junction" : "dir");
}

/** Remove a link made by linkDir without touching what it points to. */
export function unlinkDir(path: string): void {
  if (!existsSync(path)) return;
  if (WIN) rmdirSync(path);
  else unlinkSync(path);
}

/** process.env with `dir` first on PATH. Windows spells the key `Path`; keep one key. */
export function withPathFirst(dir: string, env: NodeJS.ProcessEnv = process.env): NodeJS.ProcessEnv {
  const key = Object.keys(env).find((k) => k.toUpperCase() === "PATH") ?? "PATH";
  return { ...env, [key]: `${dir}${delimiter}${env[key] ?? ""}` };
}
