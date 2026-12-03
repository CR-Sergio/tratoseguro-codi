import js from "@eslint/js";
import tseslint from "typescript-eslint";

// Browser globals the web app may read; anything else is a typo that no-undef catches.
const BROWSER = ["window", "document", "location", "navigator", "localStorage", "fetch", "setTimeout",
  "clearTimeout", "setInterval", "clearInterval", "URLSearchParams"];

// TypeScript here is only the harness (tools/, .agents/schema/). Product code is Python: ruff + pyright.
export default tseslint.config(
  { ignores: ["node_modules/", "coverage/", "dist/", "cdk.out/", ".venv/", "eslint.config.js", "web/vendor/"] },
  js.configs.recommended,
  tseslint.configs.strictTypeChecked,
  {
    languageOptions: {
      parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
    },
  },
  {
    // web/ is plain browser JavaScript with no build step, so it is linted without the TypeScript program.
    files: ["web/**/*.js"],
    extends: [tseslint.configs.disableTypeChecked],
    languageOptions: { sourceType: "module", globals: Object.fromEntries(BROWSER.map((g) => [g, "readonly"])) },
  },
);
