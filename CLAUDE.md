# TratoSeguro CoDi

P2P escrow over CoDi/SPEI. TypeScript strict, Node 22, pnpm, Postgres 16.
Build against `docs/design/` (types and invariants). Planning docs stay in the claude.ai Project.

@.claude/pstack-models.md

## Commands

- `pnpm check:fast` — typecheck, lint, context budget, unit tests. Must pass before you stop.
- `pnpm check:full` — check:fast plus integration tests (needs `DATABASE_URL`).
- `pnpm test` — unit tests only.
- `pnpm context:check` — line budgets and dead references in agent context files.
- `pnpm dev:sim --check` — Node and Postgres 16 ready? In a cloud session Postgres starts from `.claude/cloud/db.sh`.
- `pnpm receipt <id>` — runs the task's acceptance commands and writes `.agents/runs/<id>.json`.
- `pnpm lint:briefs` — checks every `.agents/tasks/*.md` TaskBrief.
- `pnpm board new|set|render|publish|pending` — the PM's board; refuses illegal state changes.
- `pnpm thread --channel <id> --message <id> --name "<id> · <title>"` — opens the Discord thread for a new request.
- `pnpm dispatch --role worker|verifier|reviewer --task <id> --branch <branch>` — PM only: starts one cloud session.
- `pnpm notify --role <role> --task <id> --text "..." [--file <log>]` — the only way to post to Discord.

## How work runs

- Every task starts with `/pstack:poteto-mode`. Delegated agents read `.agents/worker.md` first.
- One task, one branch: `agent/<id>-<slug>`. Never push to `main`; it only accepts PRs.
- Cloud workers cannot edit the judge (CI, `.claude/`, `tools/`, existing tests on main).
  If a task needs that, stop and report BLOCKED with the change you need.
- Code and commits in English. PR titles: `type(scope): subject`.

## Rules and what enforces them

Each rule here names a real enforcer. `pnpm context:check` fails if one does not exist.
Prefer adding an enforcer over adding prose.

| Rule | Enforcer |
|---|---|
| Context files stay short and reference only real commands and paths | `tools/check-context-budget.ts` |
| Workers never edit the judge or `.env*` | `tools/hooks/guard-judge.ts` |
| `domain/` does no I/O and reads no clock; switches over unions are exhaustive | `tools/eslint-domain-purity.ts` |
| A worker cannot stop without an OK receipt for its committed work | `tools/hooks/check-receipt.ts` |
| A bug fix proves its new test fails on base and passes on HEAD | `tools/receipt.ts` |
| Every brief opens with worker.md + poteto-mode and gives pointers, not pasted code | `tools/lint-briefs.ts` |
| Board states follow the lifecycle; a bug reaches PR_READY only with its test proven | `.agents/schema/board.ts` |
| A cloud session without pstack or Postgres says so before work starts | `tools/hooks/session-start.ts` |
| `main` changes only through a PR with `check:fast` and `check:full` green | GitHub ruleset on `main` |

## Always stop for a human

Force-push, deploys, migrations of `ledger` or `payments`, money rules with real funds,
messages to real users, deleting data. Everything else that is reversible: do it, then report.
