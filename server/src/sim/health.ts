// `pnpm dev:sim --check`: is this machine ready to run TratoSeguro? Exit 0 only if every check passes.
// The simulators themselves arrive in P1; this is the Doctor step they will extend.
import pg from "pg";

export type Check = { name: string; ok: boolean; detail: string };

export const DEFAULT_DATABASE_URL = "postgres://tratoseguro:tratoseguro@localhost:5432/tratoseguro";

export function checkNode(version: string): Check {
  const major = Number(/^v(\d+)/.exec(version)?.[1] ?? 0);
  return { name: "node", ok: major >= 22, detail: version };
}

export async function checkPostgres(url: string): Promise<Check> {
  const client = new pg.Client({ connectionString: url, connectionTimeoutMillis: 3000 });
  try {
    await client.connect();
    const res = await client.query<{ v: string }>("SELECT current_setting('server_version') AS v");
    const v = res.rows[0]?.v ?? "?";
    return { name: "postgres", ok: v.startsWith("16"), detail: v };
  } catch (e) {
    return { name: "postgres", ok: false, detail: `${e instanceof Error ? e.message : String(e)}. In a cloud session run: sh .claude/cloud/db.sh` };
  } finally {
    await client.end().catch(() => undefined);
  }
}

export async function runChecks(url: string): Promise<Check[]> {
  return [checkNode(process.version), await checkPostgres(url)];
}

async function main(): Promise<void> {
  if (!process.argv.includes("--check")) {
    console.error("Simulators land in P1. For now only `pnpm dev:sim --check` exists.");
    process.exit(1);
  }
  const checks = await runChecks(process.env.DATABASE_URL ?? DEFAULT_DATABASE_URL);
  for (const c of checks) console.log(`${c.ok ? "ok  " : "FAIL"} ${c.name}: ${c.detail}`);
  if (checks.some((c) => !c.ok)) process.exit(1);
}

if (import.meta.main) await main();
