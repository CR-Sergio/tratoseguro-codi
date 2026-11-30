// `pnpm dispatch --role worker|verifier|reviewer --task <id> --branch agent/<id>-<slug>`: starts one cloud
// session by firing the matching Claude Code scheduled task (API trigger). `claude --cloud "<task>"`
// needs an interactive terminal, so the PM dispatches this way. URL and token come from the PM
// machine's env (<ROLE>_FIRE_URL, <ROLE>_FIRE_TOKEN); the token is never printed.
import { parseArgs } from "node:util";
import { z } from "zod";
import { TaskId } from "../.agents/schema/task-brief.ts";

export const DispatchRole = z.enum(["worker", "verifier", "reviewer"]);
export type DispatchRole = z.infer<typeof DispatchRole>;

const FireUrl = z.string().regex(/^https:\/\/api\.anthropic\.com\/v1\/claude_code\/routines\/trig_[A-Za-z0-9]+\/fire$/, "not a scheduled-task Fire URL");
const FireResponse = z.object({ claude_code_session_url: z.url() });

export function branchFor(id: TaskId, branch: string): string {
  if (!new RegExp(`^agent/${id}-[a-z0-9-]+$`).test(branch)) throw new Error(`branch must be agent/${id}-<slug>, got ${branch}`);
  return branch;
}

// The scheduled task's saved prompt validates this exact line again before acting on it.
export function payload(id: TaskId, branch: string): string {
  return `task=${id} branch=${branchFor(id, branch)}`;
}

export type Fire = { url: string; text: string };

export function buildFire(role: DispatchRole, id: TaskId, branch: string, env: NodeJS.ProcessEnv): Fire {
  const prefix = role.toUpperCase();
  return { url: FireUrl.parse(env[`${prefix}_FIRE_URL`], { error: () => `${prefix}_FIRE_URL is missing or not a Fire URL` }), text: payload(id, branch) };
}

export function tokenFor(role: DispatchRole, env: NodeJS.ProcessEnv): string {
  const token = env[`${role.toUpperCase()}_FIRE_TOKEN`];
  if (token === undefined || token === "") throw new Error(`${role.toUpperCase()}_FIRE_TOKEN is not set on this machine`);
  return token;
}

export async function fire(req: Fire, token: string, fetchImpl: typeof fetch = fetch): Promise<string> {
  const res = await fetchImpl(req.url, {
    method: "POST",
    headers: {
      authorization: `Bearer ${token}`,
      "anthropic-beta": "experimental-cc-routine-2026-04-01",
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({ text: req.text }),
  });
  const body = await res.text();
  if (!res.ok) throw new Error(`Fire answered ${String(res.status)}: ${body.split(token).join("<token>")}`);
  return FireResponse.parse(JSON.parse(body)).claude_code_session_url;
}

async function main(): Promise<void> {
  if (process.env.CLAUDE_CODE_REMOTE === "true") throw new Error("Only the PM dispatches; workers never start other sessions.");
  const { values } = parseArgs({ options: { role: { type: "string" }, task: { type: "string" }, branch: { type: "string" }, "dry-run": { type: "boolean", default: false } } });
  const role = DispatchRole.parse(values.role);
  const req = buildFire(role, TaskId.parse(values.task), z.string().parse(values.branch), process.env);
  if (values["dry-run"]) {
    console.log(`would fire ${role}: ${req.text}`);
    return;
  }
  console.log(`session ${await fire(req, tokenFor(role, process.env))}`);
}

if (import.meta.main) await main();
