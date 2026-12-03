// `pnpm notify --role <role> --task <id> --text "<msg>" [--file <path>]...`
// The only way a worker posts to Discord. The webhook URL comes from the cloud
// environment (DISCORD_WEBHOOK_<ROLE>), never from the repo or the model.
import { readFileSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, isAbsolute, relative, resolve } from "node:path";
import { parseArgs } from "node:util";
import { z } from "zod";
import { readBrief, TaskId } from "../.agents/schema/task-brief.ts";

export const ROLES = ["impl", "fix", "verificador-features", "verificador-bugs", "verificador", "revisor-zr", "revisor", "nocturno", "tablero"] as const;
export const Role = z.enum(ROLES);
export type Role = z.infer<typeof Role>;

export const MAX_TEXT = 1900;
export const MAX_FILE_BYTES = 25 * 1024 * 1024;

export function attachable(path: string): boolean {
  const abs = resolve(path);
  const under = (dir: string): boolean => {
    const rel = relative(resolve(dir), abs);
    return rel !== "" && !rel.startsWith("..") && !isAbsolute(rel);
  };
  const inRuns = under(".agents/runs");
  const inTmp = under(tmpdir()) && !under(".");
  return (inRuns || inTmp) && !/^\.env/.test(basename(abs));
}

export function envVarFor(role: Role): string {
  return `DISCORD_WEBHOOK_${role.toUpperCase().replace(/-/g, "_")}`;
}

export function clip(text: string): string {
  return text.length <= MAX_TEXT ? text : `${text.slice(0, MAX_TEXT - 15)}\n…(recortado)`;
}

export type Post = { url: string; text: string; files: { name: string; bytes: Uint8Array }[] };

export function buildPost(webhook: string, threadId: string | undefined, text: string, files: Post["files"]): Post {
  const url = new URL(webhook);
  url.searchParams.set("wait", "true");
  if (threadId !== undefined) url.searchParams.set("thread_id", threadId);
  return { url: url.toString(), text: clip(text), files };
}

export function toFormData(post: Post): FormData {
  const form = new FormData();
  form.set("payload_json", JSON.stringify({ content: post.text, allowed_mentions: { parse: [] } }));
  post.files.forEach((f, i) => {
    form.set(`files[${String(i)}]`, new Blob([f.bytes]), f.name);
  });
  return form;
}

export async function send(post: Post, fetchImpl: typeof fetch = fetch): Promise<string> {
  for (let attempt = 0; attempt < 2; attempt++) {
    const res = await fetchImpl(post.url, { method: "POST", body: toFormData(post) });
    if (res.ok) {
      const { id } = (await res.json()) as { id?: string };
      return id ?? "?";
    }
    if (res.status === 429 && attempt === 0) {
      const { retry_after } = (await res.json()) as { retry_after: number };
      await new Promise((r) => setTimeout(r, Math.ceil(retry_after * 1000)));
      continue;
    }
    throw new Error(`Discord answered ${String(res.status)}: ${await res.text()}`);
  }
  throw new Error("Discord kept answering 429 (rate limited). Try again in a minute.");
}

async function main(): Promise<void> {
  const { values } = parseArgs({
    options: {
      role: { type: "string" },
      task: { type: "string" },
      text: { type: "string" },
      file: { type: "string", multiple: true, default: [] },
      "dry-run": { type: "boolean", default: false },
    },
  });
  const role = Role.parse(values.role);
  const text = z.string().min(1).parse(values.text);
  const threadId = values.task === undefined ? undefined : readBrief(TaskId.parse(values.task)).threadId;
  const files = values.file.map((path) => {
    if (!attachable(path)) throw new Error(`${path}: only files under .agents/runs/ or the temp folder can be attached.`);
    if (statSync(path).size > MAX_FILE_BYTES) throw new Error(`${path} is over 25 MB. Attach a smaller log or a link.`);
    return { name: basename(path), bytes: readFileSync(path) };
  });
  const webhook = process.env[envVarFor(role)];
  if (values["dry-run"]) {
    console.log(JSON.stringify({ env: envVarFor(role), threadId, text: clip(text), files: files.map((f) => f.name) }));
    return;
  }
  if (webhook === undefined || webhook === "") {
    console.error(`${envVarFor(role)} is not set. Webhook URLs live in the cloud environment settings, not in the repo.`);
    process.exit(1);
  }
  const id = await send(buildPost(webhook, threadId, text, files));
  console.log(`sent: Discord accepted message ${id} (${envVarFor(role)})`);
}

if (import.meta.main) await main();
