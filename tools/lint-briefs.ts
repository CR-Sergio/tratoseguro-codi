// `pnpm lint:briefs`: every TaskBrief opens with the two fixed lines, carries a valid
// ```json task block whose id matches its file name, points at files and symbols that exist,
// and gives pointers instead of pasted code. Line numbers drift as soon as a task lands, so a
// pointer is `path` or `path#symbol`, never `path:NNN` (F-10's worker hit drifted line pointers).
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { BRIEF_FIRST_LINE, BRIEF_SECOND_LINE, parseBrief } from "../.agents/schema/task-brief.ts";

export const MAX_PASTED_LINES = 10;

/** File text, or undefined when the path does not exist. */
export type ReadFile = (path: string) => string | undefined;

const LINE_POINTER = /([\w./-]+\.\w+):\d+(-\d+)?\b/g;

function lineFix(file: string, where: string, path: string): string {
  return `${file}: ${where} '${path}:<line>' uses line numbers, which drift. Point at the file and a symbol instead: '${path}#<function, class or constant>'.`;
}

export function checkPointer(file: string, pointer: string, read: ReadFile): string[] {
  const line = /^(.+):\d+(-\d+)?$/.exec(pointer);
  if (line) return [lineFix(file, "pointer", line[1] ?? pointer)];
  const [path = "", symbol] = pointer.split("#", 2);
  const text = read(path);
  if (text === undefined) return [`${file}: pointer '${pointer}' does not exist.`];
  if (symbol !== undefined && !new RegExp(`\\b${symbol.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`).test(text)) {
    return [`${file}: pointer '${pointer}': no symbol '${symbol}' in ${path}. Use a name that appears in the file.`];
  }
  return [];
}

export function lintBrief(file: string, text: string, read: ReadFile): string[] {
  const errors: string[] = [];
  const lines = text.split("\n");
  if (lines[0] !== BRIEF_FIRST_LINE) errors.push(`${file}: line 1 must be exactly "${BRIEF_FIRST_LINE}".`);
  if (lines[1] !== BRIEF_SECOND_LINE) errors.push(`${file}: line 2 must be exactly "${BRIEF_SECOND_LINE}".`);
  try {
    const meta = parseBrief(text);
    if (!file.endsWith(`/${meta.id}.md`)) errors.push(`${file}: id ${meta.id} does not match the file name.`);
    for (const p of meta.pointers) errors.push(...checkPointer(file, p, read));
    if (meta.zone === "red" && meta.kind === "feature" && meta.acceptance.length === 0) {
      errors.push(`${file}: a red-zone task needs acceptance commands beyond check:fast.`);
    }
  } catch (e) {
    errors.push(`${file}: ${e instanceof Error ? e.message : String(e)}`);
  }
  const prose = text.replace(/```json task\n[\s\S]*?\n```/, "");
  for (const m of prose.matchAll(LINE_POINTER)) errors.push(lineFix(file, "prose names", m[1] ?? m[0]));
  for (const m of prose.matchAll(/```[^\n]*\n([\s\S]*?)```/g)) {
    const n = (m[1] ?? "").split("\n").filter((l) => l.trim() !== "").length;
    if (n > MAX_PASTED_LINES) {
      errors.push(`${file}: a code block has ${String(n)} lines. Point to the file and a symbol (path#symbol) instead of pasting code.`);
    }
  }
  return errors;
}

const readIfExists: ReadFile = (p) => (existsSync(p) ? readFileSync(p, "utf8") : undefined);

function main(): void {
  const dir = ".agents/tasks";
  const files = readdirSync(dir).filter((f) => f.endsWith(".md"));
  const errors = files.flatMap((f) => lintBrief(`${dir}/${f}`, readFileSync(`${dir}/${f}`, "utf8"), readIfExists));
  for (const e of errors) console.error(e);
  if (errors.length > 0) process.exit(1);
  console.log(`${String(files.length)} brief(s) OK`);
}

if (import.meta.main) main();
