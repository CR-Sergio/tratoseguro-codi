// Lifecycle of every feature and bug (DISCORD-SERVIDOR §4). The PM is the only writer of
// .agents/board/<id>.json and every state change goes through `transition`.
import { z } from "zod";
import { TaskId } from "./task-brief.ts";

export const FEATURE_FLOW = ["IDEA", "SPEC_DRAFT", "SPEC_APPROVED", "PLANNED", "IN_PROGRESS", "VERIFYING", "PR_READY", "MERGED"] as const;
export const BUG_FLOW = ["REPORTED", "TRIAGED", "FIXING", "VERIFYING", "PR_READY", "MERGED"] as const;
export const State = z.enum([...new Set([...FEATURE_FLOW, ...BUG_FLOW, "BLOCKED", "GAP"])] as [string, ...string[]]);
export type State = (typeof FEATURE_FLOW)[number] | (typeof BUG_FLOW)[number] | "BLOCKED" | "GAP";

export const Verdict = z.enum(["PASS", "ISSUES", "BLOCKED", "GAP"]);
export type Verdict = z.infer<typeof Verdict>;

export const BoardEntry = z.object({
  id: TaskId,
  kind: z.enum(["feature", "bug"]),
  title: z.string().min(1),
  state: State,
  resumeTo: State.optional(),
  threadId: z.string().regex(/^\d{15,22}$/).optional(),
  pr: z.url().optional(),
  verdict: Verdict.optional(),
  updatedAt: z.iso.datetime(),
});
export type BoardEntry = Omit<z.infer<typeof BoardEntry>, "state" | "resumeTo"> & { state: State; resumeTo?: State };

export type Evidence = { receiptOk: boolean; bugProven: boolean };

export type TransitionResult = { ok: true; entry: BoardEntry } | { ok: false; reason: string };

const WORK_STATE = { feature: "IN_PROGRESS", bug: "FIXING" } as const;

function nextInFlow(kind: BoardEntry["kind"], from: State): State | undefined {
  const flow: readonly State[] = kind === "feature" ? FEATURE_FLOW : BUG_FLOW;
  const i = flow.indexOf(from);
  return i >= 0 ? flow[i + 1] : undefined;
}

export function transition(entry: BoardEntry, to: State, evidence: Evidence, now: string): TransitionResult {
  const from = entry.state;
  const deny = (reason: string): TransitionResult => ({ ok: false, reason: `${entry.id}: ${from} → ${to} denied. ${reason}` });
  if (from === "MERGED") return deny("MERGED is final.");

  if (to === "BLOCKED" || to === "GAP") {
    const resumeTo = from === "BLOCKED" || from === "GAP" ? entry.resumeTo : from;
    return { ok: true, entry: { ...entry, state: to, ...(resumeTo === undefined ? {} : { resumeTo }), updatedAt: now } };
  }
  if (from === "BLOCKED" || from === "GAP") {
    if (to !== entry.resumeTo) return deny(`Resume to ${entry.resumeTo ?? "?"}, where it stopped.`);
    const resumed: BoardEntry = { ...entry, state: to, updatedAt: now };
    delete resumed.resumeTo;
    return { ok: true, entry: resumed };
  }
  if (from === "VERIFYING" && to === WORK_STATE[entry.kind]) {
    const back: BoardEntry = { ...entry, state: to, updatedAt: now };
    delete back.verdict;
    return { ok: true, entry: back };
  }
  if (nextInFlow(entry.kind, from) !== to) return deny(`The next state is ${nextInFlow(entry.kind, from) ?? "none"}.`);
  if (to === "VERIFYING" && !evidence.receiptOk) return deny(`No OK receipt in .agents/runs/${entry.id}.json.`);
  if (to === "PR_READY") {
    if (entry.verdict !== "PASS") return deny("An independent verifier must report PASS first.");
    if (entry.kind === "bug" && !evidence.bugProven) return deny("A bug needs a receipt showing its test failing before the fix and passing after.");
    if (entry.pr === undefined) return deny("Record the PR URL first.");
  }
  return { ok: true, entry: { ...entry, state: to, updatedAt: now } };
}
