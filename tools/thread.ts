// `pnpm thread --channel <id> --message <id> --name "<B-1 · title>"`: opens a public thread on a
// Discord message and prints the thread id. The Discord channel plugin can post in threads but cannot
// create them, so the PM uses this. The bot token is read here, on the PM machine, and never printed.
import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { z } from "zod";

const Snowflake = z.string().regex(/^\d{15,22}$/, "Discord ids are 15-22 digits");
export const MAX_THREAD_NAME = 100;
const ONE_WEEK_MINUTES = 10080;

export function threadName(name: string): string {
  const clean = name.replace(/\s+/g, " ").trim();
  return clean.length <= MAX_THREAD_NAME ? clean : `${clean.slice(0, MAX_THREAD_NAME - 1)}…`;
}

export type ThreadRequest = { url: string; body: { name: string; auto_archive_duration: number } };

export function buildThreadRequest(channelId: string, messageId: string, name: string): ThreadRequest {
  return {
    url: `https://discord.com/api/v10/channels/${Snowflake.parse(channelId)}/messages/${Snowflake.parse(messageId)}/threads`,
    body: { name: threadName(name), auto_archive_duration: ONE_WEEK_MINUTES },
  };
}

export function tokenFromEnvFile(text: string): string | undefined {
  const line = text.split(/\r?\n/).find((l) => l.startsWith("DISCORD_BOT_TOKEN="));
  return line?.slice("DISCORD_BOT_TOKEN=".length).trim().replace(/^["']|["']$/g, "") || undefined;
}

function botToken(): string {
  const fromEnv = process.env.DISCORD_BOT_TOKEN;
  if (fromEnv !== undefined && fromEnv !== "") return fromEnv;
  const file = join(homedir(), ".claude", "channels", "discord", ".env");
  const token = existsSync(file) ? tokenFromEnvFile(readFileSync(file, "utf8")) : undefined;
  if (token === undefined) throw new Error("No bot token. Run /discord:configure in the PM session.");
  return token;
}

export async function createThread(req: ThreadRequest, token: string, fetchImpl: typeof fetch = fetch): Promise<string> {
  const res = await fetchImpl(req.url, {
    method: "POST",
    headers: { authorization: `Bot ${token}`, "content-type": "application/json" },
    body: JSON.stringify(req.body),
  });
  if (!res.ok) throw new Error(`Discord answered ${String(res.status)}: ${await res.text()}`);
  const { id } = (await res.json()) as { id: string };
  return id;
}

async function main(): Promise<void> {
  const { values } = parseArgs({ options: { channel: { type: "string" }, message: { type: "string" }, name: { type: "string" } } });
  const req = buildThreadRequest(z.string().parse(values.channel), z.string().parse(values.message), z.string().min(1).parse(values.name));
  const id = await createThread(req, botToken());
  console.log(`thread ${id}`);
}

if (import.meta.main) await main();
