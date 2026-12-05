Check the work in flight. The Discord plugin drops messages that webhooks post, so worker and verifier
reports never reach you on their own; this check is how you learn that a cloud session finished.

1. `git fetch -q origin` and `pnpm board render`. If no task is IN_PROGRESS, FIXING or VERIFYING,
   reply with one line ("Nada en curso.") and stop.
2. `pnpm board pending`: for each task listed, its worker pushed an OK receipt. Dispatch the verifier as
   the discord-dispatch skill says, and say so in the task's thread.
3. For each task in VERIFYING, read its Discord thread with `fetch_messages` (the `threadId` in its board
   entry). A verifier or reviewer verdict there (PASS, ISSUES, BLOCKED or GAP with a SHA) is the event:
   act on it exactly as the discord-dispatch skill's Dispatch step 5 says.
4. A task IN_PROGRESS or FIXING for more than 3 hours with no receipt: post in its thread that it looks
   stuck, with the session URL, and ask the human what to do. Do not dispatch it again on your own.
5. If anything changed, `pnpm board publish`. Post only about changes; say nothing when nothing changed.
