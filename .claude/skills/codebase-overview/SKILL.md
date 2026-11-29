---
name: codebase-overview
description: Where things live in this repo and which file to read first. Use before exploring the code for a task, instead of listing directories.
---

# Codebase overview

- `server/src/kernel/` — pure building blocks (money, ids, time). No I/O.
- `server/src/modules/<name>/` — one folder per module, entered only through its `index.ts` (from P1 on).
- `tools/` — the judge: receipt, hooks, lint rules (`tools/eslint-plugin-ts-rules/`), board, briefs lint.
- `.agents/schema/` — data shapes the scripts share: TaskBrief and the board lifecycle.
- `.agents/tasks/<id>.md` — your brief. `.agents/runs/<id>.json` — your receipt (written by `pnpm receipt`).
- `.claude/agents/` — role definitions. `.claude/settings.json` — permissions and hooks.

Read your brief's `pointers` first. When a path here stops matching the tree, the fix is a PR to this file.
