import { describe, expect, it } from "vitest";
import { BoardEntry as BoardEntrySchema, transition, type BoardEntry, type Evidence } from "../../.agents/schema/board.ts";
import { agentBranches, newest, onMain, pending, render } from "../board.ts";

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

describe("board across agent branches", () => {
  const entry = (state: BoardEntry["state"], updatedAt: string): BoardEntry => ({ id: "B-1", kind: "bug", title: "t", state, updatedAt });

  it("finds each task's branch among the pushed refs", () => {
    expect(agentBranches("origin/agent/B-1-negative-centavos-sign\norigin/main\norigin/agent/pr01-skeleton\r\norigin/agent/F-12-deal-history\n")).toEqual([
      { id: "B-1", ref: "origin/agent/B-1-negative-centavos-sign" },
      { id: "F-12", ref: "origin/agent/F-12-deal-history" },
    ]);
  });

  it("shows a task that exists only on its branch, so the PM on main sees it", () => {
    expect(newest([], [entry("FIXING", "2026-11-29T10:00:00Z")]).map((e) => e.state)).toEqual(["FIXING"]);
  });

  it("keeps the newer copy when main's checkout and the branch disagree", () => {
    expect(newest([entry("BLOCKED", "2026-11-29T09:00:00Z")], [entry("FIXING", "2026-11-29T10:00:00Z")])[0]?.state).toBe("FIXING");
    expect(newest([entry("VERIFYING", "2026-11-29T11:00:00Z")], [entry("FIXING", "2026-11-29T10:00:00Z")])[0]?.state).toBe("VERIFYING");
  });
});

describe("merged tasks", () => {
  const e = (state: BoardEntry["state"], updatedAt: string): BoardEntry => ({ id: "B-1", kind: "bug", title: "t", state, updatedAt });

  it("reads PR_READY on main as MERGED, because the entry only reaches main through its PR", () => {
    expect(onMain(e("PR_READY", "2026-11-29T19:02:58Z")).state).toBe("MERGED");
    expect(onMain(e("FIXING", "2026-11-29T19:02:58Z")).state).toBe("FIXING");
  });

  it("keeps MERGED even when a stale local copy is as new or newer", () => {
    const merged = onMain(e("PR_READY", "2026-11-29T19:02:58Z"));
    expect(newest([e("PR_READY", "2026-11-29T19:02:58Z")], [merged])[0]?.state).toBe("MERGED");
    expect(newest([e("VERIFYING", "2026-11-29T20:00:00Z")], [merged])[0]?.state).toBe("MERGED");
  });
});
