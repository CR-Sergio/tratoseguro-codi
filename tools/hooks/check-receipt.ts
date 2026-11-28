// Stop / SubagentStop hook (gates G-1, G-2). A cloud worker on an agent/<id>-<slug> branch
// cannot stop until `pnpm receipt <id>` passed on the work it committed.
// Exit 2 keeps the agent working and sends the reason back to it.
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Receipt } from "../receipt.ts";
import { currentTaskId } from "../task-context.ts";

export const MAX_BLOCKS = 8;

export type ReceiptState = {
  taskId: string | undefined;
  dirty: boolean;
  workSha: string;
  receipt: Pick<Receipt, "sha" | "ok"> | undefined;
};

export type StopVerdict = { stop: true } | { stop: false; reason: string };

export function decideStop(s: ReceiptState): StopVerdict {
  if (s.taskId === undefined) return { stop: true };
  const id = s.taskId;
  if (s.dirty) return { stop: false, reason: `Uncommitted changes. Commit your work on this branch, then run \`pnpm receipt ${id}\`.` };
  if (s.receipt === undefined) return { stop: false, reason: `No receipt. Run \`pnpm receipt ${id}\`, fix what fails, and commit .agents/runs/.` };
  if (s.receipt.sha !== s.workSha) {
    return { stop: false, reason: `Receipt is for ${s.receipt.sha.slice(0, 7)} but your work is at ${s.workSha.slice(0, 7)}. Run \`pnpm receipt ${id}\` again.` };
  }
  if (!s.receipt.ok) return { stop: false, reason: `Receipt is NOT OK. Read .agents/runs/${id}/*.log, fix, commit, and run \`pnpm receipt ${id}\` again.` };
  return { stop: true };
}

const git = (args: string[]): string => execFileSync("git", args, { encoding: "utf8" }).trim();

function readState(): ReceiptState {
  const taskId = currentTaskId();
  const dirty = git(["status", "--porcelain", "--", ".", ":!.agents/runs"]) !== "";
  const workSha = git(["log", "-1", "--format=%H", "--", ".", ":!.agents/runs"]);
  const file = taskId === undefined ? undefined : `.agents/runs/${taskId}.json`;
  const receipt = file !== undefined && existsSync(file) ? (JSON.parse(readFileSync(file, "utf8")) as Receipt) : undefined;
  return { taskId, dirty, workSha, receipt };
}

function bumpBlocks(key: string): number {
  const counter = join(tmpdir(), `check-receipt-${key.replace(/[^\w-]/g, "_")}`);
  const n = (existsSync(counter) ? Number(readFileSync(counter, "utf8")) : 0) + 1;
  writeFileSync(counter, String(n));
  return n;
}

function main(): void {
  const isWorker = process.env.CLAUDE_CODE_REMOTE === "true" || process.env.TRATOSEGURO_ROLE === "worker";
  if (!isWorker) return;
  const input = JSON.parse(readFileSync(0, "utf8")) as { session_id?: string; agent_id?: string };
  const verdict = decideStop(readState());
  if (verdict.stop) return;
  if (bumpBlocks(`${input.session_id ?? "unknown"}-${input.agent_id ?? "main"}`) > MAX_BLOCKS) {
    process.stdout.write(`BLOCKED after ${String(MAX_BLOCKS)} stop attempts: ${verdict.reason}\n`);
    process.stderr.write(`Gate released after ${String(MAX_BLOCKS)} blocks. Report BLOCKED in your thread with pnpm notify.\n`);
    return;
  }
  process.stderr.write(verdict.reason + "\n");
  process.exit(2);
}

if (import.meta.main) main();
