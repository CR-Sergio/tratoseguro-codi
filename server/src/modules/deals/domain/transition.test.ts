import { describe, expect, it } from "vitest";
import { parseRulesVersionId, parseDealId } from "../../../kernel/ids.ts";
import { mxn } from "../../../kernel/money.ts";
import type { Party } from "../../../kernel/deal-vocab.ts";
import { parseSha256Hex, type Sha256Hex } from "../../../kernel/sha256.ts";
import { addHours, parseHours, parseInstant, type Hours, type Instant } from "../../../kernel/time.ts";
import type { DealPolicy } from "../../rules/index.ts";
import { TRANSITION_EDGES } from "./edges.ts";
import type { DealInput } from "./input.ts";
import type { Actor, Deal, DealState, Signature } from "./state.ts";
import { transition } from "./transition/index.ts";

const must = <T>(r: { ok: true; value: T } | { ok: false; error: unknown }): T => {
  if (!r.ok) throw new Error(JSON.stringify(r.error));
  return r.value;
};
const hours = (n: number): Hours => must(parseHours(n));
const at = (n: number): Instant => must(parseInstant(n));
const hash = (c: string): Sha256Hex => must(parseSha256Hex(c.repeat(64)));
const H1 = hash("a");
const NOW = at(1_000_000);
const AMOUNT = mxn.fromCentavos(150_000n);

const policy: DealPolicy = {
  rulesVersionId: must(parseRulesVersionId("rules-1")),
  maxDealAmount: mxn.fromCentavos(10_000_000n),
  inspectionHoursOptions: [hours(0)],
  proposalTtl: hours(24),
  fundingTtl: hours(48),
  shipBy: hours(72),
  meetupBy: hours(72),
  disputeResponseWithin: hours(48),
};
const dealIn = (state: DealState): Deal => ({ id: must(parseDealId("deal-1")), amount: AMOUNT, policy, state });
const party = (p: Party): Actor => ({ kind: "PARTY", party: p });
const SYSTEM: Actor = { kind: "SYSTEM" };
const sig = (p: Party, h: Sha256Hex = H1, when: Instant = NOW): DealInput => ({ kind: "Sign", signature: { party: p, termsHash: h, at: when } });
const signature = (p: Party): Signature => ({ party: p, termsHash: H1, at: NOW });

const EXPIRES = addHours(NOW, policy.proposalTtl);
const proposed: DealState = { kind: "Proposed", termsHash: H1, expiresAt: EXPIRES };
const partial: DealState = { kind: "PartiallySigned", termsHash: H1, expiresAt: EXPIRES, first: signature("BUYER") };
const timer: DealInput = { kind: "TimerFired", timer: "PROPOSAL_EXPIRY" };

describe("Propose", () => {
  it("moves Draft to Proposed with the frozen proposal window and schedules expiry", () => {
    const r = must(transition(dealIn({ kind: "Draft" }), { kind: "Propose", termsHash: H1 }, { now: NOW, actor: party("SELLER") }));
    expect(r).toMatchObject({ kind: "Changed", next: proposed, effects: [{ kind: "ScheduleTimer", timer: "PROPOSAL_EXPIRY", at: EXPIRES }] });
  });
  it("rejects a proposal from the system and a second proposal", () => {
    const input: DealInput = { kind: "Propose", termsHash: H1 };
    expect(transition(dealIn({ kind: "Draft" }), input, { now: NOW, actor: SYSTEM })).toMatchObject({ ok: false, error: { reason: "ACTOR_NOT_ALLOWED" } });
    expect(transition(dealIn(proposed), input, { now: NOW, actor: party("SELLER") })).toMatchObject({ ok: false, error: { reason: "INVALID_STATE" } });
  });
});

describe("Sign", () => {
  it("first signature leads to PartiallySigned keeping the proposal expiry", () => {
    const r = must(transition(dealIn(proposed), sig("BUYER"), { now: NOW, actor: party("BUYER") }));
    expect(r).toMatchObject({ kind: "Changed", next: partial });
  });
  it("rejects a signature over a stale terms hash", () => {
    const stale = sig("BUYER", hash("b"));
    for (const state of [proposed, partial]) {
      expect(transition(dealIn(state), stale, { now: NOW, actor: party("BUYER") })).toMatchObject({ ok: false, error: { reason: "STALE_TERMS_HASH" } });
    }
  });
  it("rejects the same party signing twice", () => {
    expect(transition(dealIn(partial), sig("BUYER"), { now: NOW, actor: party("BUYER") })).toMatchObject({ ok: false, error: { reason: "DUPLICATE_SIGNER" } });
  });
  it("rejects a signature on behalf of the other party", () => {
    expect(transition(dealIn(proposed), sig("SELLER"), { now: NOW, actor: party("BUYER") })).toMatchObject({ ok: false, error: { reason: "ACTOR_NOT_ALLOWED" } });
  });
  it("second signature opens funding: due is the deal amount, nothing received", () => {
    const later = at(NOW + 5_000);
    const r = must(transition(dealIn(partial), sig("SELLER", H1, later), { now: later, actor: party("SELLER") }));
    const deadline = addHours(later, policy.fundingTtl);
    expect(r).toMatchObject({
      kind: "Changed",
      next: { kind: "AwaitingFunds", termsHash: H1, due: AMOUNT, received: 0n, fundingDeadline: deadline },
      effects: [{ kind: "RequestSeal", termsHash: H1 }, { kind: "ScheduleTimer", timer: "FUNDING_EXPIRY", at: deadline }],
    });
    if (r.kind === "Changed" && r.next.kind === "AwaitingFunds") expect(r.next.signatures.map((s) => s.party)).toEqual(["BUYER", "SELLER"]);
  });
  it("rejects signing once expired or withdrawn", () => {
    for (const state of [{ kind: "Expired", at: NOW }, { kind: "Withdrawn", by: "BUYER", at: NOW }] as const) {
      expect(transition(dealIn(state), sig("BUYER"), { now: NOW, actor: party("BUYER") })).toMatchObject({ ok: false, error: { reason: "INVALID_STATE" } });
    }
  });
});

describe("Withdraw", () => {
  it.each([proposed, partial])("a party withdraws from %j", (state) => {
    const r = must(transition(dealIn(state), { kind: "Withdraw" }, { now: NOW, actor: party("SELLER") }));
    expect(r).toMatchObject({ kind: "Changed", next: { kind: "Withdrawn", by: "SELLER", at: NOW } });
  });
  it("rejects withdrawal by the system or from a Draft", () => {
    expect(transition(dealIn(proposed), { kind: "Withdraw" }, { now: NOW, actor: SYSTEM })).toMatchObject({ ok: false, error: { reason: "ACTOR_NOT_ALLOWED" } });
    expect(transition(dealIn({ kind: "Draft" }), { kind: "Withdraw" }, { now: NOW, actor: party("BUYER") })).toMatchObject({ ok: false, error: { reason: "INVALID_STATE" } });
  });
});

describe("TimerFired PROPOSAL_EXPIRY", () => {
  it.each([proposed, partial])("expires %j once the deadline is reached", (state) => {
    const r = must(transition(dealIn(state), timer, { now: EXPIRES, actor: SYSTEM }));
    expect(r).toMatchObject({ kind: "Changed", next: { kind: "Expired", at: EXPIRES } });
  });
  it("is stale before the deadline", () => {
    expect(must(transition(dealIn(proposed), timer, { now: at(EXPIRES - 1), actor: SYSTEM }))).toEqual({ kind: "NoOp", why: "STALE_TIMER" });
  });
  it("is stale after the proposal was already signed by both", () => {
    const awaiting: DealState = {
      kind: "AwaitingFunds", termsHash: H1, signatures: [signature("BUYER"), signature("SELLER")], due: AMOUNT, received: mxn.fromCentavos(0n), fundingDeadline: at(EXPIRES + 1),
    };
    expect(must(transition(dealIn(awaiting), timer, { now: at(EXPIRES + 10), actor: SYSTEM }))).toEqual({ kind: "NoOp", why: "STALE_TIMER" });
  });
  it("is rejected outside the proposal states and AwaitingFunds", () => {
    for (const state of [{ kind: "Draft" }, { kind: "Withdrawn", by: "BUYER", at: NOW }, { kind: "Expired", at: NOW }] as const) {
      expect(transition(dealIn(state), timer, { now: at(EXPIRES + 1), actor: SYSTEM })).toMatchObject({ ok: false, error: { reason: "INVALID_STATE" } });
    }
  });
});

describe("inputs outside this slice", () => {
  it("are rejected, never thrown", () => {
    const later: DealInput[] = [{ kind: "RequestCancel" }, { kind: "AcceptCancel" }, { kind: "TimerFired", timer: "FUNDING_EXPIRY" }];
    for (const input of later) {
      expect(transition(dealIn(proposed), input, { now: NOW, actor: SYSTEM })).toMatchObject({ ok: false, error: { reason: "INVALID_STATE", input: input.kind } });
    }
  });
});

describe("TRANSITION_EDGES", () => {
  it("every Changed result matches one edge, and every edge is exercised", () => {
    const states: DealState[] = [{ kind: "Draft" }, proposed, partial, { kind: "Expired", at: NOW }, { kind: "Withdrawn", by: "BUYER", at: NOW }];
    const inputs: DealInput[] = [{ kind: "Propose", termsHash: H1 }, sig("BUYER"), sig("SELLER"), { kind: "Withdraw" }, timer];
    const actors: Actor[] = [party("BUYER"), party("SELLER"), SYSTEM];
    const hit = new Set<string>();
    for (const state of states) for (const input of inputs) for (const actor of actors) {
      const r = transition(dealIn(state), input, { now: EXPIRES, actor });
      if (r.ok && r.value.kind === "Changed") {
        const to = r.value.next.kind;
        const edge = TRANSITION_EDGES.find((e) => e.from === state.kind && e.input === input.kind && e.to === to);
        expect(edge, `${state.kind} --${input.kind}--> ${to}`).toBeDefined();
        hit.add(`${state.kind}|${input.kind}|${to}`);
      }
    }
    expect([...hit].sort()).toEqual(TRANSITION_EDGES.map((e) => `${e.from}|${e.input}|${e.to}`).sort());
  });
});
