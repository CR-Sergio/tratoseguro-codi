// Which task is this checkout working on? The branch name when it follows agent/<id>-<slug>;
// otherwise the one TaskBrief this branch adds over origin/main. Switching branches does not hide it.
import { execFileSync } from "node:child_process";
import type { TaskId } from "../.agents/schema/task-brief.ts";

// No npm imports here: the SessionStart and Stop hooks load this before dependencies may exist.
export function taskIdFromBranch(branch: string): TaskId | undefined {
  return /^agent\/([FB]-\d+)-/.exec(branch)?.[1];
}

export function taskIdFromChangedFiles(files: readonly string[]): TaskId | undefined {
  const ids = [...new Set(files.flatMap((f) => /^\.agents\/tasks\/([FB]-\d+)\.md$/.exec(f)?.[1] ?? []))];
  return ids.length === 1 ? ids[0] : undefined;
}

export function currentTaskId(cwd?: string): TaskId | undefined {
  const git = (args: string[]): string => {
    try {
      return execFileSync("git", args, { encoding: "utf8", cwd, stdio: ["ignore", "pipe", "ignore"] }).trim();
    } catch {
      return "";
    }
  };
  return (
    taskIdFromBranch(git(["rev-parse", "--abbrev-ref", "HEAD"])) ??
    taskIdFromChangedFiles(git(["diff", "--name-only", "origin/main...HEAD", "--", ".agents/tasks"]).split("\n"))
  );
}
