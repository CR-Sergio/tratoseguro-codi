import { stringParser, type Brand } from "./brand.ts";

export type Sha256Hex = Brand<string, "Sha256Hex">;

/** 64 lowercase hex characters. */
export const parseSha256Hex = stringParser("Sha256Hex", (s) => /^[0-9a-f]{64}$/.test(s));
