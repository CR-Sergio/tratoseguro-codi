import { describe, expect, it } from "vitest";
import { DEFAULT_DATABASE_URL } from "./database-url.ts";
import { checkNode, checkPostgres } from "./health.ts";

const url = process.env.DATABASE_URL ?? DEFAULT_DATABASE_URL;

describe("dev:sim --check", () => {
  it("reaches Postgres 16 at DATABASE_URL", async () => {
    const c = await checkPostgres(url);
    expect(c, c.detail).toMatchObject({ ok: true });
  });

  it("reports a clear failure when Postgres is not there", async () => {
    const c = await checkPostgres("postgres://nobody:x@127.0.0.1:1/none");
    expect(c.ok).toBe(false);
    expect(c.detail).toContain(".claude/cloud/db.sh");
  });

  it("requires Node 22 or newer", () => {
    expect(checkNode("v22.12.0").ok).toBe(true);
    expect(checkNode("v20.18.0").ok).toBe(false);
  });
});
