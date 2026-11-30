import { err, ok, type Result } from "./result.ts";

export type Brand<T, B extends string> = T & { readonly __brand: B };

export type ParseError = { kind: "EMPTY" | "INVALID_FORMAT"; what: string; input: string };

/** The only place a string brand is minted. Callers get it through a named parser. */
export function stringParser<B extends string>(what: B, valid: (s: string) => boolean = (s) => s !== "") {
  return (input: string): Result<Brand<string, B>, ParseError> =>
    input === "" ? err({ kind: "EMPTY", what, input }) : valid(input) ? ok(input as Brand<string, B>) : err({ kind: "INVALID_FORMAT", what, input });
}
