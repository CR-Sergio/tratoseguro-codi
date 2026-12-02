import js from "@eslint/js";
import tseslint from "typescript-eslint";

// TypeScript here is only the harness (tools/, .agents/schema/). Product code is Python: ruff + pyright.
export default tseslint.config(
  { ignores: ["node_modules/", "coverage/", "dist/", "cdk.out/", ".venv/", "eslint.config.js"] },
  js.configs.recommended,
  tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
  },
);
