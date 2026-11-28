// Keeps agent context files short and honest: line budgets (enforcement rule 26)
// and every command or path they name must exist (rule 27).
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";

export type ContextFile = { path: string; text: string };

const BUDGETS: readonly { match: RegExp; max: number }[] = [
  { match: /^CLAUDE\.md$/, max: 80 },
  { match: /^server\/src\/modules\/[^/]+\/CLAUDE\.md$/, max: 40 },
  { match: /^\.claude\/rules\/[^/]+\.md$/, max: 30 },
];

const PNPM_BUILTINS = new Set(["install", "i", "add", "remove", "exec", "dlx", "run", "-r", "--filter", "update", "why"]);

const PATH_ROOTS = /^(\.claude|\.agents|\.github|server|tools|docs|apps|packages|formal|verification|bank-connector)\//;

export function checkContext(
  files: readonly ContextFile[],
  scripts: ReadonlySet<string>,
  exists: (path: string) => boolean,
): string[] {
  const errors: string[] = [];
  for (const file of files) {
    const budget = BUDGETS.find((b) => b.match.test(file.path));
    const lines = file.text.trimEnd().split("\n").length;
    if (budget !== undefined && lines > budget.max) {
      errors.push(
        `${file.path}: ${String(lines)} lines, budget is ${String(budget.max)}. Context file over budget. Encode the rule as lint/type/test and delete the prose.`,
      );
    }
    for (const [, script] of file.text.matchAll(/`pnpm ([\w:-]+)[^`]*`/g)) {
      if (script !== undefined && !scripts.has(script) && !PNPM_BUILTINS.has(script)) {
        errors.push(`${file.path}: names \`pnpm ${script}\`, which is not a script in package.json. Add the script or delete the line.`);
      }
    }
    for (const [, ref] of file.text.matchAll(/`([^`\s]+)`/g)) {
      if (ref === undefined || !PATH_ROOTS.test(ref) || /[<*{]/.test(ref)) continue;
      if (!exists(ref.replace(/:\d+(-\d+)?$/, ""))) {
        errors.push(`${file.path}: names enforcer or path '${ref}', which does not exist. Create it or delete the line.`);
      }
    }
  }
  return errors;
}

function contextFiles(root: string): ContextFile[] {
  const paths = ["CLAUDE.md"];
  const rulesDir = join(root, ".claude/rules");
  if (existsSync(rulesDir)) paths.push(...readdirSync(rulesDir).map((f) => `.claude/rules/${f}`));
  const modulesDir = join(root, "server/src/modules");
  if (existsSync(modulesDir)) {
    for (const m of readdirSync(modulesDir)) {
      if (existsSync(join(modulesDir, m, "CLAUDE.md"))) paths.push(`server/src/modules/${m}/CLAUDE.md`);
    }
  }
  return paths.map((path) => ({ path, text: readFileSync(join(root, path), "utf8") }));
}

function main(): void {
  const root = process.cwd();
  const pkg = JSON.parse(readFileSync(join(root, "package.json"), "utf8")) as { scripts: Record<string, string> };
  const errors = checkContext(contextFiles(root), new Set(Object.keys(pkg.scripts)), (p) => existsSync(join(root, p)));
  for (const e of errors) console.error(e);
  if (errors.length > 0) process.exit(1);
}

if (import.meta.main) main();
