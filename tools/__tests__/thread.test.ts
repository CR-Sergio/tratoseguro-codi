import { describe, expect, it } from "vitest";
import { buildThreadRequest, createThread, MAX_THREAD_NAME, threadName, tokenFromEnvFile } from "../thread.ts";

const CH = "1576323382100631632";
const MSG = "1576494246817701972";

describe("thread", () => {
  it("opens the thread on the message, archived after a week of silence", () => {
    const req = buildThreadRequest(CH, MSG, "B-1 · monto negativo sin signo");
    expect(req.url).toBe(`https://discord.com/api/v10/channels/${CH}/messages/${MSG}/threads`);
    expect(req.body).toEqual({ name: "B-1 · monto negativo sin signo", auto_archive_duration: 10080 });
  });

  it("keeps names within Discord's 100-character limit", () => {
    expect(threadName("x".repeat(300)).length).toBe(MAX_THREAD_NAME);
    expect(threadName("  B-2   ·  algo \n raro ")).toBe("B-2 · algo raro");
  });

  it("rejects ids that are not Discord snowflakes, so message text cannot reach the URL", () => {
    expect(() => buildThreadRequest("../../guilds", MSG, "x")).toThrow();
    expect(() => buildThreadRequest(CH, "1; rm -rf /", "x")).toThrow();
  });

  it("reads the token from the plugin's .env, with or without quotes and CRLF", () => {
    expect(tokenFromEnvFile("FOO=1\r\nDISCORD_BOT_TOKEN=abc.def\r\n")).toBe("abc.def");
    expect(tokenFromEnvFile('DISCORD_BOT_TOKEN="abc"')).toBe("abc");
    expect(tokenFromEnvFile("OTHER=1")).toBeUndefined();
  });

  it("sends the bot token as a header and returns the new thread id", async () => {
    let auth = "";
    const fake = ((_u: string, init: { headers: Record<string, string> }) => {
      auth = init.headers.authorization ?? "";
      return Promise.resolve(new Response(JSON.stringify({ id: "1576999999999999999" }), { status: 201 }));
    }) as unknown as typeof fetch;
    expect(await createThread(buildThreadRequest(CH, MSG, "x"), "tok", fake)).toBe("1576999999999999999");
    expect(auth).toBe("Bot tok");
  });

  it("fails loudly when Discord refuses", async () => {
    const fake = (() => Promise.resolve(new Response("Missing Permissions", { status: 403 }))) as unknown as typeof fetch;
    await expect(createThread(buildThreadRequest(CH, MSG, "x"), "tok", fake)).rejects.toThrow("403");
  });
});
