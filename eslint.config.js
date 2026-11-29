import js from "@eslint/js";
import tseslint from "typescript-eslint";
import tsRules from "./tools/eslint-plugin-ts-rules/index.ts";

export default tseslint.config(
  { ignores: ["node_modules/", "coverage/", "dist/", "eslint.config.js"] },
  js.configs.recommended,
  tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
  },
  {
    files: ["server/**/*.ts", "bank-connector/**/*.ts", "packages/http-contract/**/*.ts"],
    plugins: { "ts-rules": tsRules },
    rules: { "ts-rules/no-number-money": "error" },
  },
  {
    files: ["server/src/kernel/money.ts"],
    rules: { "ts-rules/no-number-money": "off" },
  },
);
