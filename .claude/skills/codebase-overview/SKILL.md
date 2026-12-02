---
name: codebase-overview
description: Where things live in this repo and which file to read first. Use before exploring the code for a task, instead of listing directories.
---

# Codebase overview

- `docs/hackathon/ARCHITECTURE.md` — the architecture, DynamoDB keys and state machine. Read first.
- `backend/trato/domain/` — pure state machine: `model.py` (types), `transition.py`, `edges.py`, `ledger.py`, `money.py`.
- `backend/trato/service.py` — the one write path: load, transition, atomic commit, retry.
- `backend/trato/adapters/` — `store.py` (DynamoDB single table), `pey_http.py`, `webhooks.py`, `fakes.py`, `aws.py`.
- `backend/trato/handlers/` — Lambda entry points: `api.py`, `pey_webhook.py`, `outbox.py`, `timers.py`.
- `backend/tests/` — pytest. `conftest.py` is the slice harness (moto + FakePey + `env.drain()` for streams).
- `infra/stack.py` — the CDK stack. `infra/tests/` asserts the template.
- `web/` — static frontend deployed to S3 + CloudFront.
- `tools/` — the judge: receipt, hooks, `domain_purity.py`, `bounty_audit.py`, board, briefs lint.
- `.agents/tasks/<id>.md` — your brief. `.agents/runs/<id>.json` — your receipt (written by `pnpm receipt`).

Read your brief's `pointers` first. When a path here stops matching the tree, the fix is a PR to this file.
