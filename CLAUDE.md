# TratoSeguro CoDi

P2P escrow demo over CoDi (pey) for the pey hackathon. Product: Python 3.13 Lambdas + API Gateway
HTTP API + one DynamoDB table + S3/CloudFront, all deployed by AWS CDK (Python) in `infra/stack.py`.
The harness (`tools/`, `.agents/`) stays TypeScript on Node 22. Read `docs/hackathon/ARCHITECTURE.md`;
event rules that shape the work: `docs/hackathon/RULES.md`. Several versions of one task: skill `bakeoff`.

@.claude/pstack-models.md

## Commands

- `pnpm check:fast` — the one gate: TS harness checks, then `pnpm py:check` (`tools/check_py.py`: ruff, pyright, domain purity, pytest, cdk synth, bounty audit; each failure prints its fix). Must pass before you stop.
- `pnpm check:full` — check:fast, then `pnpm py:full`: 5000-example properties and `tools/negative_controls.py` (each enforcer rejects its mistake).
- `pnpm py:test` — the pytest step only. One file: `.venv/bin/pytest <path>`.
- `pnpm dev` — the PWA on http://127.0.0.1:8787 with the real API handler on moto and FakePey; `POST /dev/pay/<dealId>` pays the QR.
- `python3 .claude/skills/verify/drive.py <journey>|all --out <dir>` — drives the app in Chromium like a user (skill `verify`).
- `TABLE_NAME=<table> PYTHONPATH=backend .venv/bin/python -m trato.ops <deal id>|--all` — read-only report: state, ledger, late funds, `UNMATCHED#`.
- `pnpm synth` — offline `cdk synth` into `cdk.out/`. No AWS credentials needed.
- `pnpm env:check` — Node deps and `.venv` ready? Setup: `pnpm install --frozen-lockfile && pnpm py:setup`.
- `docker/levantar.sh` (`.cmd` on Windows) — the same app in Docker; `docker/check.sh` runs `check:fast` there. Python pins: edit `requirements-dev.in`, regenerate `requirements-dev.txt`.
- `pnpm receipt <id>` — runs the task's acceptance commands and writes `.agents/runs/<id>.json`.
- `pnpm lint:briefs` — checks every `.agents/tasks/*.md` TaskBrief.
- `pnpm context:check` — line budgets and dead references in agent context files.
- `pnpm board new|set|render|publish|pending` — the PM's board; refuses illegal state changes.
- `pnpm thread --channel <id> --message <id> --name "<id> · <title>"` — opens the Discord thread for a new request.
- `pnpm dispatch --role worker|verifier|reviewer --task <id> --branch <branch>` — PM only: starts one cloud session.
- `pnpm notify --role <role> --task <id> --text "..." [--file <log>]` — the only way to post to Discord.

## Where code goes

- `backend/trato/domain/` — pure `transition(deal, input, ctx)`, money, ledger, edges. No I/O.
- `backend/trato/adapters/` — DynamoDB store, pey HTTP client, Standard Webhooks, fakes.
- `backend/trato/handlers/` — one module per Lambda: api, pey_webhook, outbox, timers.
- `backend/tests/` — pytest; `backend/tests/conftest.py` gives the moto + FakePey slice harness.
- `web/` — the mobile-first PWA (no build step). Look and voice: `design/README.md` (the manual).
- `design/` — the design system, read-only: manual, `tokens.json`, component READMEs and previews.

## How work runs

- Every task starts with `/pstack:poteto-mode`. Delegated agents read `.agents/worker.md` first.
- One task, one branch: `agent/<id>-<slug>`. Never push to `main`; it only accepts PRs.
- Cloud workers cannot edit the judge (CI, `.claude/`, `tools/`, configs, existing tests on main).
  If a task needs that, stop and report BLOCKED with the change you need.
- Code and commits in English. PR titles: `type(scope): subject`.

## Rules and what enforces them

Each rule here names a real enforcer. `pnpm context:check` fails if one does not exist.
Prefer adding an enforcer over adding prose.

| Rule | Enforcer |
|---|---|
| `domain/` does no I/O, reads no clock, draws no randomness; no swallowing `case _:` | `tools/domain_purity.py` |
| Every `match` over a union lists every variant | `pyproject.toml` (pyright `reportMatchNotExhaustive`) |
| A transition changes state only along a declared edge; funding never exceeds the deal amount | `backend/tests/test_properties.py` |
| A ledger transaction cannot exist unbalanced | `backend/trato/domain/ledger.py` (`LedgerTx.__post_init__`) |
| State, ledger, outbox and dedupe keys commit in one conditional transaction | `backend/tests/test_slice.py` |
| Every Lambda is Python; API Gateway + DynamoDB only (the architecture's stack) | `tools/bounty_audit.py` |
| Every API route proxies to a Python Lambda; no secret value in the template | `infra/tests/test_stack.py` |
| No test opens a network connection (AWS, pey) | `tools/no_network.py` (pytest plugin) |
| `web/` uses only design tokens: no raw colors, gradients, other fonts or blurred shadows | `tools/design_system.py` |
| Context files stay short and reference only real commands and paths | `tools/check-context-budget.ts` |
| Workers never edit the judge or `.env*` | `tools/hooks/guard-judge.ts` |
| A worker cannot stop without an OK receipt for its committed work | `tools/hooks/check-receipt.ts` |
| A bug fix proves its new test fails on base and passes on HEAD (vitest or pytest) | `tools/receipt.ts` |
| Every brief opens with worker.md + poteto-mode; pointers are `path#symbol`, never line numbers or pasted code | `tools/lint-briefs.ts` |
| Board states follow the lifecycle; a bug reaches PR_READY only with its test proven | `.agents/schema/board.ts` |
| A cloud session without pstack or the Python venv says so before work starts | `tools/hooks/session-start.ts` |
| `main` changes only through a PR with `check:fast` and `check:full` green | GitHub ruleset on `main` |

## Always stop for a human

Deploys (`cdk deploy`), anything with the real pey API key or real money, the pey account and
CLABE, force-push, messages to real users, deleting data or the table, other people's real data in
demos, videos or the repo. No test calls AWS or pey:
use `backend/trato/adapters/fakes.py` and moto. Everything else that is reversible: do it, then report.
