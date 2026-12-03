import { describe, expect, it } from "vitest";
import { lintBrief } from "../lint-briefs.ts";

const exists = (p: string) => (p === "tools/receipt.ts" ? "export function writeReceipt() {}\n" : undefined);
const meta = (over: Record<string, unknown> = {}) =>
  JSON.stringify({ id: "F-1", kind: "feature", slug: "x", zone: "green", playbook: "feature", pointers: ["tools/receipt.ts"], acceptance: [], ...over });
const brief = (body = "", m = meta()) => `Read .agents/worker.md before anything else.\n/pstack:poteto-mode\n\nGoal.\n\n\`\`\`json task\n${m}\n\`\`\`\n${body}`;

describe("lint-briefs", () => {
  it("accepts a well-formed brief", () => {
    expect(lintBrief(".agents/tasks/F-1.md", brief(), exists)).toEqual([]);
  });

  it("rejects a brief that does not open with the worker.md and poteto-mode lines", () => {
    const errors = lintBrief(".agents/tasks/F-1.md", brief().split("\n").slice(2).join("\n"), exists);
    expect(errors).toHaveLength(2);
  });

  it("rejects 11 pasted lines of code and accepts 10", () => {
    const code = (n: number) => "\n```ts\n" + Array.from({ length: n }, (_, i) => `const a${String(i)} = 1;`).join("\n") + "\n```\n";
    expect(lintBrief(".agents/tasks/F-1.md", brief(code(11)), exists)).toEqual([expect.stringContaining("path#symbol")]);
    expect(lintBrief(".agents/tasks/F-1.md", brief(code(10)), exists)).toEqual([]);
  });

  it("rejects pointers that do not exist and ids that do not match the file", () => {
    expect(lintBrief(".agents/tasks/F-1.md", brief("", meta({ pointers: ["src/nope.ts"] })), exists)).toEqual([expect.stringContaining("does not exist")]);
    expect(lintBrief(".agents/tasks/F-2.md", brief(), exists)).toEqual([expect.stringContaining("does not match")]);
  });

  it("rejects path:line pointers and line numbers in prose, with the symbol fix", () => {
    const pointer = lintBrief(".agents/tasks/F-1.md", brief("", meta({ pointers: ["tools/receipt.ts:12-30"] })), exists);
    expect(pointer).toEqual([expect.stringContaining("'tools/receipt.ts#<function, class or constant>'")]);
    const prose = lintBrief(".agents/tasks/F-1.md", brief("See `backend/tests/test_slice.py:85`."), exists);
    expect(prose).toEqual([expect.stringContaining("'backend/tests/test_slice.py:<line>' uses line numbers")]);
  });

  it("accepts path#symbol when the symbol is in the file, rejects it when it is not", () => {
    expect(lintBrief(".agents/tasks/F-1.md", brief("", meta({ pointers: ["tools/receipt.ts#writeReceipt"] })), exists)).toEqual([]);
    expect(lintBrief(".agents/tasks/F-1.md", brief("", meta({ pointers: ["tools/receipt.ts#writeRecei"] })), exists)).toEqual([
      expect.stringContaining("no symbol 'writeRecei'"),
    ]);
  });

  it("requires bugs to name their new failing test file", () => {
    expect(lintBrief(".agents/tasks/B-1.md", brief("", meta({ id: "B-1", kind: "bug", playbook: "bug-fix" })), exists)).toHaveLength(1);
  });
});
