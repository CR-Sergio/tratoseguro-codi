# Plan: Dec 5 to Dec 12, 2026

**Changed on 2026-12-05:** the team dropped both bounties to focus 100% on the app. The WooCommerce and
Shopify tasks below are cancelled; the human tasks for pey, AWS, the postulation and the video still
stand, because the general prize needs a real CoDi charge in production (`docs/hackathon/RULES.md`).

**Status on 2026-12-08**, from `git log` on `main` (PR numbers in brackets):

## App work, in order

| Id | Task | Zone | Status |
|---|---|---|---|
| F-12..F-16 | The phone app: deal journey, passkeys, email accounts, home, history, account, hidden deals | mixed | merged (#20, #24, #25, #27, #28) |
| F-17 | Photos of the item, sealed into the signed terms (`docs/design/photos.md`) | red | merged (#31) |
| B-2..B-5 | Bug fixes: clean 4xx on malformed input, account recovery locks a thief out, crafted links refused, the CoDi QR never outlives the deal | red | merged (#38, #39, #37, #36) |
| F-18 | Cancel a deal before any CoDi charge exists | red | merged (#42) |
| F-19 | API throttling, a configurable demo cap (`maxAmountMxn`), a demo notice, a read-only ops report | green | merged (#44) |
| F-20 | A closing receipt for every finished deal, with a print layout | green | merged (#43) |
| F-21 | `drive.py` journeys for recovery, proof and email change | green | merged (#40) |
| F-22 | Email notices to account holders when the other party acts | green | merged (#48) |
| F-23 | The other party's record (deals closed without dispute, account age) before signing | green | merged (#49) |
| F-24 | Playwright pinned in `requirements-dev.txt`, `pnpm dev` honors the demo cap and notice, `drive.py` cancel and receipt journeys, this status | green | merged (#46) |
| F-25 | Small interface fixes from the audit | red | merged (#50) |
| F-26 | Late funds go back to the buyer by themselves; cancel while nothing is paid | red | merged (#51) |
| B-6 | The gate keeps failure messages in the pytest tail | judge | merged (#45) |
| F-27 | Design of the minimal dispute, with the team as mediator (`docs/design/disputes.md`) | green | merged (#47) |
| F-33 | Reproducible setup: `docker/` (app and gate in Docker), `.devcontainer/`, every Python package pinned (`requirements-dev.in` to `requirements-dev.txt`), a README that says how to run it | judge | in flight |

Next: disputes F-28 to F-32 (`docs/design/disputes.md`), once the owner answers its open questions. Not yet chosen: mutual rating when a deal closes; demo hardening (seed
data, error page). Out: shipping by courier, WhatsApp, KYC.
The human tasks H-1 to H-9 below are not recorded in `git log` (no deploy, no real CoDi payment).

The rest of this file is the original plan, kept for its human tasks (H-1 to H-9). Its F-numbers
collide with the tasks above; new tasks continue from F-18.

The table in the original plan below is stale: its F-numbers mean other tasks, and the connectors are cancelled.

## Original plan

Goal: a working production demo with a real CoDi charge, the WooCommerce and Shopify connectors,
and a video of 3 minutes or less, submitted by Dec 12 at noon CDMX (hard close 23:59).
Two humans (A, B) run the H-tasks and the PM bot; cloud workers run the F-tasks, one branch each.

Rules for the order: external risks first (pey account, CLABE, first real payment), the escrow core
before the connectors, WooCommerce before Shopify. A bounty done well beats two half done.

## Human-only tasks

These touch real money, accounts, credentials, deploys or the submission. No agent does them.

| Id | Day | Owner | Task | Done when |
|---|---|---|---|---|
| H-1 | Dec 2 | A | pey portal account, API key, register the team's own CLABE (up to 5 business days), use pey's test CLABE until then. Ask pey the 7 questions in `hackaton-pey.md` (legal@ for model C). | Key works; emails sent |
| H-2 | Dec 2 | B | AWS account, $5 budget alarm, `cdk bootstrap`. Review and merge this architecture PR (it edits the judge). | `main` green on CI |
| H-3 | Dec 2 | A | Create the project in the hackathon portal (Postulación) and enroll it in both bounties. | Portal shows it; deadline is Dec 10 23:59 |
| H-4 | Dec 3 | B | Create secret `tratoseguro/pey` = `{apiKey, webhookSecret}` by hand (the stack only references it), then `cdk deploy`; set `PeyWebhookUrl` in pey. Pay a real $0.01 QR from a bank app. Check the webhook's fields and that `GET /transaction` returns `payableId` = `codiQrId`. | Deal reaches FUNDED from a real payment; CloudWatch shows the verified webhook |
| H-5 | Dec 5 | A | WordPress + WooCommerce test store (hosting or local tunnel); Shopify Partner account and dev store. | Both reachable over HTTPS |
| H-6 | Dec 8 | B | Switch to the team's CLABE if active; rerun the $0.01 payment. Create one merchant secret per connector store. | Woo and Shopify each charge with their own key |
| H-7 | Dec 10 | A+B | Postulación closes 23:59. Check members and bounties. Freeze scope. | Portal confirmed |
| H-8 | Dec 11 | A+B | Record the video (real bank-app payment, second payment, expiry timer, both connectors). Write the 500-word description, 1,000-word test instructions, prior-components declaration (TS repo, libraries). | A stranger follows the instructions alone |
| H-9 | Dec 12 | A | Submit before noon. Test the public demo logged out, from another network. No large deploys. | Portal shows the submission |

## Agent tasks, in dispatch order

Zone red = money rules or ledger; the brief lists acceptance commands beyond `pnpm check:fast`.
Size: S under 2 h of agent time, M half a day, L a day. Every F-task needs H-2 merged first.

| Id | Title | Zone | Size | Depends on | Day |
|---|---|---|---|---|---|
| F-10 | Second payment to the same QR is recorded as LATE_FUNDS and does not re-fund (done on this branch; brief archived) | red | S | none | done |
| F-11 | WooCommerce plugin skeleton creates a pey charge through `backend/peyconnect` (brief ready) | green | M | H-2 | Dec 2 |
| F-14 | Pay screen: QR image, amount, concept, expiry countdown, live status; handover pass shown as a QR and scanned with the phone camera | green | M | H-2 | Dec 2 |
| F-15 | CoDi push charge (`POST /codi/pn`, 10-digit phone) as an alternative to the QR; push expiry handled by the FUNDING timer, since pey sends no event | red | M | F-10 | Dec 3 |
| F-12 | Connector webhook: per-merchant pey webhook URL and `whsec_`, verify, dedupe, re-check, then call the store's signed callback; Woo marks the order with `payment_complete()` | green | M | F-11 | Dec 4 |
| F-19 | Ops page: `UNMATCHED#` and `LATE_FUNDS` items per deal, read-only | green | S | F-10 | Dec 4 |
| F-13 | WooCommerce blocks checkout (`AbstractPaymentMethodType` + `registerPaymentMethod`) | green | M | F-11 | Dec 5 |
| F-18 | Payment link option in the connectors (`payment_link.status_updated`) | green | S | F-12 | Dec 6 |
| F-16 | Shopify custom app: manual payment method, `orders/create` -> pey charge -> QR on the thank-you page and email; webhook -> `orderMarkAsPaid` | green | L | F-12 | Dec 7-8 |
| F-20 | Demo hardening: `DEMO_HOUR_MS` set to minutes, seed script, API throttling on the HTTP API stage, error page | green | S | F-14 | Dec 9 |
| F-21 | Connector packaging: WordPress zip and readme, Shopify app README and install steps, CDK outputs documented | green | S | F-13, F-16 | Dec 9 |
| F-22 | Stretch: WhatsApp notification for the `Notify` effects | green | M | F-20 | Dec 10 if time |

## Calendar

| Day | Humans | Agents (dispatched by the PM, at most 3 at once) |
|---|---|---|
| Wed Dec 2 | H-1, H-2 (merge this branch), H-3 | F-11, F-14 |
| Thu Dec 3 | H-4: deploy, first real $0.01 payment through the webhook | F-15 |
| Fri Dec 4 | Review and merge F-11, F-14, F-15 the same day | F-12, F-19 |
| Sat Dec 5 | H-5: WordPress and Shopify stores reachable | F-13 |
| Sun Dec 6 | Try the Woo plugin with a real $0.01 order | F-18 |
| Mon Dec 7 | Test the deal flow from two phones; file what hurts as briefs | F-16 (day 1) |
| Tue Dec 8 | H-6: own CLABE, per-merchant secrets | F-16 (day 2) |
| Wed Dec 9 | Freeze features. Disclaimer and security pass | F-20, F-21 |
| Thu Dec 10 | H-7: portal confirmed (closes 23:59) | F-22 only if everything above merged; else fixes |
| Fri Dec 11 | H-8: video and texts; a stranger follows the test instructions | fixes only |
| Sat Dec 12 | H-9: submit before noon. No deploys after it | none |

## Cut order if time runs out

1. F-22 (WhatsApp), then F-18 (payment links): nice to have, not judged on their own.
2. F-13 (Woo blocks checkout): the classic checkout still works for the bounty demo.
3. F-16 (Shopify) before any Woo task: one bounty done well beats two half done.
4. F-15 (push charge) last among features; the QR alone earns the CoDi criterion.
5. Never cut: H-4, F-12, F-14, H-8, H-9. They are the 30 % CoDi criterion, a bounty and the submission.

## Dependency check

- Every agent task waits for H-2 (this branch merged). F-10 is done, so F-15 and F-19 are unblocked by it.
- Free on Dec 2: F-11 and F-14 (different folders: `backend/peyconnect`, `web`).
- Blocked on a human: F-12 and F-16 need H-5 stores to try them; H-6 needs F-11 merged.
- Chains: F-11 -> F-12 -> F-18 and F-16; F-11 -> F-13; F-14 -> F-20; F-13 + F-16 -> F-21.
- Critical path: H-1 (pey key) -> H-2 -> H-4 (first real payment) -> F-14 -> H-8 (video) -> H-9.
  pey's own CLABE (up to 5 business days from H-1) is off the critical path: the test CLABE works.

## How the humans run the agents

- PM chat writes each brief from this table with `pnpm board new`, checks it with `pnpm lint:briefs`,
  and starts it with `pnpm dispatch --role worker --task <id> --branch agent/<id>-<slug>`.
- At most 3 workers at once; F-11 and F-14 run in parallel on Dec 2 because they touch different
  folders (`backend/peyconnect`, `web`).
- A worker stops only with an OK receipt (`pnpm receipt <id>`). A human reviews and merges each PR
  the same day, because the next brief builds on `main`.
- Anything that needs a judge change (`tools/`, CI, `pyproject.toml`) comes back as BLOCKED; a human
  makes that change in a small red-zone PR.

## Daily checkpoint (10 minutes, both humans)

1. `pnpm board render`: what merged, what is BLOCKED.
2. Is today's H-task done? If pey or AWS slips, move the dependent F-tasks, not the deadlines.
3. One real $0.01 payment through the deployed `main` after each merge that touched money.
