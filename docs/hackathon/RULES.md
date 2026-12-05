# Hackatón México 2026: rules that shape this repo

Source: https://hackatonmexico.com/reglas (updated 2026-11-04). This is a paraphrased checklist of
the rules that change what we build. When in doubt, the official page wins.

## Dates (CDMX, UTC-6)

- Postulation closes 2026-12-10 23:59: project name, short description with how it uses CoDi via
  the pey API, full member list. Not postulated means it cannot be delivered.
- Delivery closes 2026-12-12 23:59, no late entries. Judging 12-14 Dec, results 14 Dec.
- Keep demo, video and repo reachable at least until results (recommended until 2027-01-31).
  No substantial changes to a live demo between close and results.

## What makes a project count

- Real integration: at least one CoDi charge (QR, push or link) created through the pey API in
  production, and the project reacts to its result (webhook). Simulated or decorative does not count.
- Disqualifying: collecting for third parties, charging accounts not owned by the credential holder,
  deceiving payers about who charges, how much or why, mass unsolicited charges.
- The name cannot suggest an official pey or Banco de México product ("usa CoDi" is fine).
- Prior code is allowed only if declared in the delivery; the CoDi integration must be new.
  AI use is allowed without disclosure.
- Credentials never in a public repo or in client-side code. Report a leak to pey within 24 h.
- Demos, videos and repos use only fictitious or the team's own data: no other people's names,
  phone numbers, accounts or CLABEs. The project needs its own privacy notice for personal data.
- Mobile apps must follow pey's documentation security guidelines. There are no app-store or
  native-vs-web rules; any public link (web, app or test link) is a valid demo.

## Deliverables (all mandatory; one missing or broken at close = not delivered)

1. Name and description, up to 500 words, saying how the pey API is used.
2. Public demo usable without an invitation (test credentials if it needs login).
3. Video, max 3 minutes, showing a full CoDi charge from request to the project's reaction.
4. Declaration of prior and third-party components (or "none").
5. Test instructions, up to 1,000 words.
6. Final member list. The repository is optional.

## Judging

Weighted 1-10 scores: CoDi and pey API 30%, impact 25%, technical execution 15%, experience and
design 15%, originality 15%. Ties: CoDi score, then impact. Judges may ask for a 20-minute live demo
or repo access; answer within 48 hours.

## Bounties

Not pursued: the team dropped both bounties on 2026-12-05 to focus on the app. The rules below
are kept for reference; the stack they asked for stays because the app is built on it.

- Enroll per project in the Portal before postulation closes. Each bounty needs its own separable
  deliverable; the same deliverable cannot go to two sponsors.
- The winner assigns the deliverable to the sponsor (every member signs) and licenses any prior
  component it needs. Bounty and general prizes are compatible.
- pey's bounty stack (from the prizes page): whole project on AWS CDK, Lambda + API Gateway in
  Python, DynamoDB. Enforced by `tools/bounty_audit.py`.
