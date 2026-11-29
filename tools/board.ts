// `pnpm board <command>`: the PM's only way to change .agents/board, and the #tablero renderer.
//   new <id> <feature|bug> <title> [--thread <id>]   create an entry (IDEA or REPORTED)
//   set <id> <STATE> [--pr <url>] [--verdict <V>]   move it, if the lifecycle allows
//   render                             print the #tablero message
//   publish                            edit the pinned #tablero message through its webhook
//   pending                            tasks whose OK receipt still waits for a verifier
import { execFileSync } from "node:child_process";
import { existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { BoardEntry, State, transition, Verdict, type Evidence } from "../.agents/schema/board.ts";
import { TaskId } from "../.agents/schema/task-brief.ts";
import { bugProven, type Receipt } from "./receipt.ts";
import { clip } from "./notify.ts";

const DIR = ".agents/board";

export function evidenceFor(id: string, readReceipt: (id: string) => Receipt | undefined = loadReceipt): Evidence {
  const r = readReceipt(id);
  return {
    receiptOk: r?.ok === true,
    bugProven: r?.ok === true && r.bug !== undefined && bugProven(r.bug),
  };
}

// Each task's entry and receipt live on its own agent/<id>-<slug> branch, written by the PM and the
// worker there. The PM reads the board from main, so the read commands also look at every pushed
// agent branch. Local copies win only when newer (the PM ran `board set` and has not pushed yet).
function git(...args: string[]): string | undefined {
  try {
    return execFileSync("git", args, { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
  } catch {
    return undefined;
  }
}

export function agentBranches(refs: string): { id: string; ref: string }[] {
  return refs
    .split(/\r?\n/)
    .map((r) => /^(origin\/agent\/([FB]-\d+)-[a-z0-9-]+)$/.exec(r.trim()))
    .flatMap((m) => (m?.[1] === undefined || m[2] === undefined ? [] : [{ id: m[2], ref: m[1] }]));
}

let remote: { entries: BoardEntry[]; receipts: Map<string, Receipt> } | undefined;

function loadRemote(): NonNullable<typeof remote> {
  if (remote !== undefined) return remote;
  git("fetch", "--quiet", "--prune", "origin", "+refs/heads/agent/*:refs/remotes/origin/agent/*", "+refs/heads/main:refs/remotes/origin/main");
  remote = { entries: [], receipts: new Map() };
  for (const f of (git("ls-tree", "--name-only", `origin/main:${DIR}`) ?? "").split(/\r?\n/).filter((n) => n.endsWith(".json"))) {
    const entry = git("show", `origin/main:${DIR}/${f}`);
    if (entry !== undefined) remote.entries.push(onMain(BoardEntry.parse(JSON.parse(entry)) as BoardEntry));
  }
  for (const { id, ref } of agentBranches(git("for-each-ref", "--format=%(refname:short)", "refs/remotes/origin/agent/") ?? "")) {
    const entry = git("show", `${ref}:${DIR}/${id}.json`);
    if (entry !== undefined) remote.entries.push(BoardEntry.parse(JSON.parse(entry)) as BoardEntry);
    const receipt = git("show", `${ref}:.agents/runs/${id}.json`);
    if (receipt !== undefined) remote.receipts.set(id, JSON.parse(receipt) as Receipt);
  }
  return remote;
}

// An entry reaches main only through its task's PR, and it leaves the branch as PR_READY.
// So PR_READY on main means that PR merged: no board-only PR to record it.
export function onMain(e: BoardEntry): BoardEntry {
  return e.state === "PR_READY" ? { ...e, state: "MERGED" } : e;
}

export function newest(local: readonly BoardEntry[], pushed: readonly BoardEntry[]): BoardEntry[] {
  const byId = new Map<string, BoardEntry>();
  for (const e of [...pushed, ...local]) {
    const seen = byId.get(e.id);
    if (seen?.state === "MERGED") continue;
    if (seen === undefined || e.state === "MERGED" || e.updatedAt >= seen.updatedAt) byId.set(e.id, e);
  }
  return [...byId.values()].sort((a, b) => a.id.localeCompare(b.id, "en", { numeric: true }));
}

function loadReceipt(id: string): Receipt | undefined {
  const f = `.agents/runs/${id}.json`;
  // The committed receipt on the task's branch is the evidence; a local file is only a fallback.
  return loadRemote().receipts.get(id) ?? (existsSync(f) ? (JSON.parse(readFileSync(f, "utf8")) as Receipt) : undefined);
}

function load(id: string): BoardEntry {
  if (!existsSync(`${DIR}/${id}.json`)) throw new Error(`${id} is not in this checkout. Run \`git switch\` to its agent/${id}-<slug> branch, then set, commit and push.`);
  return BoardEntry.parse(JSON.parse(readFileSync(`${DIR}/${id}.json`, "utf8"))) as BoardEntry;
}

function save(e: BoardEntry): void {
  writeFileSync(`${DIR}/${e.id}.json`, JSON.stringify(e, null, 2) + "\n");
}

export function loadAll(): BoardEntry[] {
  const local = existsSync(DIR)
    ? readdirSync(DIR)
        .filter((f) => f.endsWith(".json"))
        .map((f) => load(f.replace(/\.json$/, "")))
    : [];
  return newest(local, loadRemote().entries);
}

const ICON: Record<string, string> = { MERGED: "✅", PR_READY: "🟢", VERIFYING: "🔍", BLOCKED: "⛔", GAP: "🕳️" };

export function render(entries: readonly BoardEntry[], now: string): string {
  const open = entries.filter((e) => e.state !== "MERGED");
  const merged = entries.filter((e) => e.state === "MERGED").length;
  const line = (e: BoardEntry) => `${ICON[e.state] ?? "•"} \`${e.id}\` **${e.state}** ${e.title}${e.pr === undefined ? "" : ` — <${e.pr}>`}`;
  const section = (kind: BoardEntry["kind"], label: string) => {
    const rows = open.filter((e) => e.kind === kind).map(line);
    return `__${label}__\n${rows.length === 0 ? "—" : rows.join("\n")}`;
  };
  return clip(`**Tablero** · ${now.slice(0, 16).replace("T", " ")} UTC\n\n${section("feature", "Features")}\n\n${section("bug", "Bugs")}\n\nMerged: ${String(merged)}`);
}

export function pending(entries: readonly BoardEntry[], ev: (id: string) => Evidence = evidenceFor): string[] {
  return entries.filter((e) => (e.state === "IN_PROGRESS" || e.state === "FIXING") && ev(e.id).receiptOk).map((e) => e.id);
}

async function publish(): Promise<void> {
  const hook = process.env.DISCORD_WEBHOOK_TABLERO;
  const messageId = process.env.DISCORD_TABLERO_MESSAGE_ID;
  if (hook === undefined || messageId === undefined) {
    console.error("Set DISCORD_WEBHOOK_TABLERO and DISCORD_TABLERO_MESSAGE_ID on the PM machine.");
    process.exit(1);
  }
  const url = new URL(hook);
  url.pathname += `/messages/${messageId}`;
  const res = await fetch(url, {
    method: "PATCH",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ content: render(loadAll(), new Date().toISOString()), allowed_mentions: { parse: [] } }),
  });
  if (!res.ok) throw new Error(`Discord answered ${String(res.status)}: ${await res.text()}`);
}

async function main(): Promise<void> {
  const { positionals, values } = parseArgs({
    allowPositionals: true,
    options: { pr: { type: "string" }, verdict: { type: "string" }, thread: { type: "string" } },
  });
  const [cmd, ...args] = positionals;
  if ((cmd === "new" || cmd === "set") && process.env.CLAUDE_CODE_REMOTE === "true") {
    console.error("Only the PM changes the board. Workers report through pnpm notify and their receipt.");
    process.exit(1);
  }
  const now = new Date().toISOString();
  switch (cmd) {
    case "new": {
      const [rawId, kind, ...title] = args;
      const id = TaskId.parse(rawId);
      if (existsSync(`${DIR}/${id}.json`)) throw new Error(`${id} already exists.`);
      const k = kind === "bug" ? "bug" : kind === "feature" ? "feature" : undefined;
      if (k === undefined || !id.startsWith(k === "bug" ? "B-" : "F-")) throw new Error("Use `new F-<n> feature <title>` or `new B-<n> bug <title>`.");
      const entry: BoardEntry = { id, kind: k, title: title.join(" "), state: k === "bug" ? "REPORTED" : "IDEA", updatedAt: now };
      save(BoardEntry.parse(values.thread === undefined ? entry : { ...entry, threadId: values.thread }) as BoardEntry);
      return;
    }
    case "set": {
      const [rawId, rawState] = args;
      const entry = load(TaskId.parse(rawId));
      const withMeta: BoardEntry = {
        ...entry,
        ...(values.pr === undefined ? {} : { pr: values.pr }),
        ...(values.verdict === undefined ? {} : { verdict: Verdict.parse(values.verdict) }),
      };
      const result = transition(withMeta, State.parse(rawState) as BoardEntry["state"], evidenceFor(entry.id), now);
      if (!result.ok) {
        console.error(result.reason);
        process.exit(1);
      }
      save(result.entry);
      return;
    }
    case "render":
      console.log(render(loadAll(), now));
      return;
    case "publish":
      await publish();
      return;
    case "pending":
      for (const id of pending(loadAll())) console.log(`verify ${id}`);
      return;
    default:
      console.error("Usage: pnpm board new|set|render|publish|pending");
      process.exit(1);
  }
}

if (import.meta.main) await main();
