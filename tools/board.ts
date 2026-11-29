// `pnpm board <command>`: the PM's only way to change .agents/board, and the #tablero renderer.
//   new <id> <feature|bug> <title> [--thread <id>]   create an entry (IDEA or REPORTED)
//   set <id> <STATE> [--pr <url>] [--verdict <V>]   move it, if the lifecycle allows
//   render                             print the #tablero message
//   publish                            edit the pinned #tablero message through its webhook
//   pending                            tasks whose OK receipt still waits for a verifier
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

function loadReceipt(id: string): Receipt | undefined {
  const f = `.agents/runs/${id}.json`;
  return existsSync(f) ? (JSON.parse(readFileSync(f, "utf8")) as Receipt) : undefined;
}

function load(id: string): BoardEntry {
  return BoardEntry.parse(JSON.parse(readFileSync(`${DIR}/${id}.json`, "utf8"))) as BoardEntry;
}

function save(e: BoardEntry): void {
  writeFileSync(`${DIR}/${e.id}.json`, JSON.stringify(e, null, 2) + "\n");
}

export function loadAll(): BoardEntry[] {
  return readdirSync(DIR)
    .filter((f) => f.endsWith(".json"))
    .map((f) => load(f.replace(/\.json$/, "")));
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
