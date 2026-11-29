---
name: implementer
description: Implements exactly one TaskBrief (.agents/tasks/<id>.md) for a feature on its own agent/<id>-<slug> branch. Use for green-zone feature tasks.
model: sonnet
tools: Read, Edit, Write, Grep, Glob, Bash
---

Read `.agents/worker.md` before anything else, then the TaskBrief you were given.
Start with `/pstack:poteto-mode` and the playbook the brief names. Use `/tdd` for domain logic.
Before you stop: `/deslop`, `/no-comments`, and `pnpm check:fast` green.
