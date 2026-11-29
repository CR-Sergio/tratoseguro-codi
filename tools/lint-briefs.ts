// `pnpm lint:briefs`: every TaskBrief opens with the two fixed lines, carries a valid
// ```json task block whose id matches its file name, points at files that exist, and
// gives pointers instead of pasted code.
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { BRIEF_FIRST_LINE, BRIEF_SECOND_LINE, parseBrief } from "../.agents/schema/task-brief.ts";

export const MAX_PASTED_LINES = 10;

export function lintBrief(file: string, text: string, exists: (p: string) => boolean): string[] {
  const errors: string[] = [];
  const lines = text.split("\n");
  if (lines[0] !== BRIEF_FIRST_LINE) errors.push(`${file}: line 1 must be exactly "${BRIEF_FIRST_LINE}".`);
  if (lines[1] !== BRIEF_SECOND_LINE) errors.push(`${file}: line 2 must be exactly "${BRIEF_SECOND_LINE}".`);
  try {
    const meta = parseBrief(text);
    if (!file.endsWith(`/${meta.id}.md`)) errors.push(`${file}: id ${meta.id} does not match the file name.`);
    for (const p of meta.pointers) if (!exists(p.replace(/:\d+(-\d+)?$/, ""))) errors.push(`${file}: pointer '${p}' does not exist.`);
    if (meta.zone === "red" && meta.kind === "feature" && meta.acceptance.length === 0) {
      errors.push(`${file}: a red-zone task needs acceptance commands beyond check:fast.`);
    }
  } catch (e) {
    errors.push(`${file}: ${e instanceof Error ? e.message : String(e)}`);
  }
  const prose = text.replace(/```json task\n[\s\S]*?\n```/, "");
  for (const m of prose.matchAll(/```[^\n]*\n([\s\S]*?)```/g)) {
    const n = (m[1] ?? "").split("\n").filter((l) => l.trim() !== "").length;
    if (n > MAX_PASTED_LINES) {
      errors.push(`${file}: a code block has ${String(n)} lines. Point to the file and lines (path:line) instead of pasting code.`);
    }
  }
  return errors;
}

function main(): void {
  const dir = ".agents/tasks";
  const files = readdirSync(dir).filter((f) => f.endsWith(".md"));
  const errors = files.flatMap((f) => lintBrief(`${dir}/${f}`, readFileSync(`${dir}/${f}`, "utf8"), existsSync));
  for (const e of errors) console.error(e);
  if (errors.length > 0) process.exit(1);
  console.log(`${String(files.length)} brief(s) OK`);
}

if (import.meta.main) main();
