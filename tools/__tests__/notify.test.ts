import { describe, expect, it } from "vitest";
import { attachable, buildPost, clip, envVarFor, MAX_TEXT, send } from "../notify.ts";

describe("notify", () => {
  it("only attaches run logs or temp files, never .env", () => {
    expect(attachable(".agents/runs/B-1/fail.log")).toBe(true);
    expect(attachable(".env")).toBe(false);
    expect(attachable("server/src/kernel/money.ts")).toBe(false);
  });

  it("maps each role to its own environment variable", () => {
    expect(envVarFor("impl")).toBe("DISCORD_WEBHOOK_IMPL");
    expect(envVarFor("verificador-bugs")).toBe("DISCORD_WEBHOOK_VERIFICADOR_BUGS");
  });

  it("clips text to Discord's limit with room to spare", () => {
    expect(clip("x".repeat(5000)).length).toBeLessThanOrEqual(MAX_TEXT);
    expect(clip("hola")).toBe("hola");
  });

  it("posts into the task thread and waits for Discord's answer", () => {
    const post = buildPost("https://discord.com/api/webhooks/1/abc", "123", "hola", []);
    const url = new URL(post.url);
    expect(url.searchParams.get("thread_id")).toBe("123");
    expect(url.searchParams.get("wait")).toBe("true");
  });

  it("sends the text and the files as multipart, with mentions disabled", async () => {
    let body: FormData | undefined;
    const fake = ((_url: string, init: { body: FormData }) => {
      body = init.body;
      return Promise.resolve(new Response(JSON.stringify({ id: "999" }), { status: 200 }));
    }) as unknown as typeof fetch;
    const id = await send(buildPost("https://discord.com/api/webhooks/1/abc", undefined, "@everyone hola", [{ name: "fail.log", bytes: new TextEncoder().encode("boom") }]), fake);
    expect(id).toBe("999");
    const raw = body?.get("payload_json");
    expect(typeof raw).toBe("string");
    const payload = JSON.parse(raw as string) as { content: string; allowed_mentions: { parse: string[] } };
    expect(payload.allowed_mentions.parse).toEqual([]);
    const file = body?.get("files[0]");
    expect(file instanceof File && file.name).toBe("fail.log");
  });

  it("retries once after a 429 and then fails loudly", async () => {
    let calls = 0;
    const fake = (() => {
      calls++;
      return Promise.resolve(new Response(JSON.stringify({ retry_after: 0.01 }), { status: 429 }));
    }) as unknown as typeof fetch;
    await expect(send(buildPost("https://discord.com/api/webhooks/1/abc", undefined, "x", []), fake)).rejects.toThrow("429");
    expect(calls).toBe(2);
  });
});
