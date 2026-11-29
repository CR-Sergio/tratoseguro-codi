import { describe, expect, it } from "vitest";
import { BoardEntry as BoardEntrySchema, transition, type BoardEntry, type Evidence } from "../../.agents/schema/board.ts";
import { pending, render } from "../board.ts";

const NOW = "2026-11-28T20:00:00.000Z";
const none: Evidence = { receiptOk: false, bugProven: false };
const proven: Evidence = { receiptOk: true, bugProven: true };
const bug = (state: BoardEntry["state"], extra: Partial<BoardEntry> = {}): BoardEntry => ({
  id: "B-1", kind: "bug", title: "mxn.add", state, updatedAt: NOW, ...extra,
});
const feature = (state: BoardEntry["state"], extra: Partial<BoardEntry> = {}): BoardEntry => ({
  id: "F-1", kind: "feature", title: "hitos", state, updatedAt: NOW, ...extra,
});

describe("board lifecycle", () => {
  it("walks a bug through its flow one step at a time", () => {
    expect(transition(bug("REPORTED"), "TRIAGED", none, NOW).ok).toBe(true);
    expect(transition(bug("REPORTED"), "FIXING", none, NOW).ok).toBe(false);
  });

  it("only enters VERIFYING with an OK receipt", () => {
    expect(transition(bug("FIXING"), "VERIFYING", none, NOW).ok).toBe(false);
    expect(transition(bug("FIXING"), "VERIFYING", proven, NOW).ok).toBe(true);
  });

  it("never lets a bug reach PR_READY without a failing-then-passing test", () => {
    const ready = bug("VERIFYING", { verdict: "PASS", pr: "https://github.com/x/y/pull/1" });
    const r = transition(ready, "PR_READY", { receiptOk: true, bugProven: false }, NOW);
    expect(r.ok).toBe(false);
    expect(transition(ready, "PR_READY", proven, NOW).ok).toBe(true);
  });

  it("needs an independent PASS and a PR before PR_READY", () => {
    expect(transition(feature("VERIFYING", { pr: "https://github.com/x/y/pull/1" }), "PR_READY", proven, NOW).ok).toBe(false);
    expect(transition(feature("VERIFYING", { verdict: "PASS" }), "PR_READY", proven, NOW).ok).toBe(false);
  });

  it("sends work back after ISSUES and resumes after BLOCKED", () => {
    expect(transition(feature("VERIFYING"), "IN_PROGRESS", none, NOW).ok).toBe(true);
    const blocked = transition(feature("IN_PROGRESS"), "BLOCKED", none, NOW);
    expect(blocked.ok && blocked.entry.resumeTo).toBe("IN_PROGRESS");
    if (!blocked.ok) return;
    expect(transition(blocked.entry, "PR_READY", proven, NOW).ok).toBe(false);
    const resumed = transition(blocked.entry, "IN_PROGRESS", none, NOW);
    expect(resumed.ok && resumed.entry.resumeTo).toBeUndefined();
  });

  it("does not let BLOCKED skip ahead to work it never reached", () => {
    const blocked = transition(feature("IDEA"), "BLOCKED", none, NOW);
    expect(blocked.ok && transition(blocked.entry, "IN_PROGRESS", none, NOW).ok).toBe(false);
  });

  it("drops a PASS verdict when work goes back, so a new verifier must run", () => {
    const back = transition(feature("VERIFYING", { verdict: "PASS", pr: "https://github.com/x/y/pull/1" }), "IN_PROGRESS", none, NOW);
    expect(back.ok && back.entry.verdict).toBeUndefined();
  });

  it("treats MERGED as final", () => {
    expect(transition(bug("MERGED"), "BLOCKED", none, NOW).ok).toBe(false);
  });
});

describe("board entry", () => {
  it("keeps the Discord thread id so every update lands in the same thread", () => {
    expect(BoardEntrySchema.parse(bug("REPORTED", { threadId: "1576999999999999999" })).threadId).toBe("1576999999999999999");
    expect(() => BoardEntrySchema.parse(bug("REPORTED", { threadId: "not-an-id" }))).toThrow();
  });
});

describe("board output", () => {
  it("renders open work by kind and counts merged", () => {
    const text = render([bug("FIXING"), feature("MERGED")], NOW);
    expect(text).toContain("`B-1` **FIXING**");
    expect(text).toContain("Merged: 1");
    expect(text).not.toContain("F-1");
  });

  it("lists work whose OK receipt waits for a verifier", () => {
    const ev = (id: string): Evidence => (id === "B-1" ? proven : none);
    expect(pending([bug("FIXING"), feature("IN_PROGRESS")], ev)).toEqual(["B-1"]);
  });
});
