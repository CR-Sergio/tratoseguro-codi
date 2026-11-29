// A TaskBrief is `.agents/tasks/<id>.md`: two fixed opening lines, prose for the agent,
// and one ```json task block that scripts read (receipt, notify, board).
import { readFileSync } from "node:fs";
import { z } from "zod";

export const BRIEF_FIRST_LINE = "Read .agents/worker.md before anything else.";
export const BRIEF_SECOND_LINE = "/pstack:poteto-mode";

export const TaskId = z.string().regex(/^[FB]-\d+$/, "Task ids are F-<n> (feature) or B-<n> (bug)");
export type TaskId = z.infer<typeof TaskId>;

const Common = z.object({
  id: TaskId,
  slug: z.string().regex(/^[a-z0-9-]+$/),
  zone: z.enum(["green", "red"]),
  playbook: z.enum(["feature", "bug-fix", "refactoring", "perf-issue", "investigation"]),
  threadId: z.string().regex(/^\d+$/).optional(),
  pointers: z.array(z.string()).min(1),
  acceptance: z.array(z.string().min(1)),
});

export const TaskMeta = z.discriminatedUnion("kind", [
  Common.extend({ kind: z.literal("feature") }),
  Common.extend({
    kind: z.literal("bug"),
    bugTest: z.string().regex(/\.test\.ts$/, "bugTest is the path of the new failing test file"),
  }),
]);
export type TaskMeta = z.infer<typeof TaskMeta>;

export function parseBrief(text: string): TaskMeta {
  const block = /```json task\n([\s\S]*?)\n```/.exec(text)?.[1];
  if (block === undefined) throw new Error("TaskBrief has no ```json task block");
  return TaskMeta.parse(JSON.parse(block));
}

export function briefPath(id: TaskId): string {
  return `.agents/tasks/${id}.md`;
}

export function readBrief(id: TaskId): TaskMeta {
  return parseBrief(readFileSync(briefPath(id), "utf8"));
}

export function taskIdFromBranch(branch: string): TaskId | undefined {
  const m = /^agent\/([FB]-\d+)-/.exec(branch);
  return m?.[1];
}
