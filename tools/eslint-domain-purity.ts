// Enforcement rule 8: `domain/` is pure. Shared by eslint.config.js and its test, so the test
// proves the block that CI actually runs.
import type { Linter } from "eslint";

export const DOMAIN_GLOB = "server/src/**/domain/**/*.ts";
export const PURITY_MESSAGE = "domain/ does no I/O and reads no clock. Take 'now' from ctx; inject Clock/IdGen.";

const io = ["node:*", "fs", "path", "pg", "kysely", "zod", "pino", "fastify", "undici"];

export const domainPurityRules: Linter.RulesRecord = {
  "no-restricted-imports": [
    "error",
    {
      patterns: [
        { group: io, message: PURITY_MESSAGE },
        { group: ["**/store/**", "**/app/**", "**/edge/**", "**/sim/**", "**/platform/**"], message: PURITY_MESSAGE },
      ],
    },
  ],
  "no-restricted-globals": ["error", ...["Date", "fetch", "setTimeout", "setInterval", "process", "crypto", "performance"].map((name) => ({ name, message: PURITY_MESSAGE }))],
  "no-restricted-properties": ["error", { object: "Math", property: "random", message: PURITY_MESSAGE }],
};
