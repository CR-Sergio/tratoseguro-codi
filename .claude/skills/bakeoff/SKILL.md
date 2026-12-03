---
name: bakeoff
description: Build one task several times in parallel, each attempt by the same worker model in its own cloud VM, then judge the running results and keep the best. Use for "bakeoff", "haz varias versiones", screens or flows where the right shape is unclear (UI, a new journey, a bounty connector). Not for bugs or one-line changes.
---

# Bakeoff

The pstack **arena** skill compares different models in local worktrees. A bakeoff runs the **same**
worker K times, each in its own cloud session (its own VM, ports, browser and venv), so every attempt
can run the app, take screenshots, fail, fix and try again without touching the others. Read the
arena skill's Phases D and E; this skill replaces only Frame and Fan out.

## Frame (PM, local)

1. Write one TaskBrief `.agents/tasks/<id>.md` as usual. Its acceptance must include `pnpm check:fast`
   and an evidence command that renders the result, for UI:
   `.venv/bin/python backend/tests/dev_server.py` plus a Playwright screenshot of each screen into
   `docs/bakeoff/<id>/` (committed on the candidate branch). Name the judging rubric in the brief
   (3 to 6 criteria; for UI always include `design/README.md` §11 checklist and the 15% "experience
   and design" criterion from `docs/hackathon/ARCHITECTURE.md`).
2. Pick K (default 3, at most 4; each is a full worker session against the plan's usage).
3. For c in 1..K create branch `agent/<id>-c<c>-<slug>` from main with the brief committed, and push it.
4. `pnpm board new <id> ...` once; post in the thread which branches race.

## Fan out (PM)

For each candidate: `pnpm dispatch --role worker --task <id> --branch agent/<id>-c<c>-<slug>`.
Post every session URL in the thread. Candidates never read each other's branches.

## Judge and keep the best (PM)

1. Wait until `pnpm board pending` shows a receipt for each branch (a branch with no OK receipt drops out).
2. `pnpm dispatch --role verifier` on each surviving branch. Only PASS branches stay.
3. Judge locally with one Agent from a different model family than the workers: it reads each
   branch's diff and `docs/bakeoff/<id>/` screenshots and scores the brief's rubric per criterion,
   citing files. You read every candidate too (arena Phase D) before picking.
4. Pick the base. Graft at most 1 to 2 things from the others in a fresh worker run on the base branch
   (new brief `<id>` addendum), never by merging branches.
5. Open the PR from the base branch only. Close the other branches with a thread message naming why.
   Red zone still needs the reviewer and a code-owner approval.

## Rules

- Same model for every candidate: the variable is the attempt, not the model.
- Each candidate's evidence (receipt, screenshots) lives on its own branch; nothing shared.
- A candidate that edits the judge or `design/` is disqualified, not merged.
