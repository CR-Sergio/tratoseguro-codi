# Minimal disputes, decided by the team

This design adds the fourth actor of the SRS, the dispute mediator, in its smallest useful form. The
owner chose this version, with the team as the mediator. The seller of an in-person deal can stop the
meetup refund by opening a dispute. Both parties file evidence. A team member then releases the whole
amount to the seller or returns it to the buyer. If nobody decides by the deadline, the money goes back
to the buyer.

The design builds on `docs/hackathon/ARCHITECTURE.md`, `docs/design/deals-domain.md`, the `refunding`
field of F-26 (`.agents/tasks/F-26.md`), and the notices of F-22 (`.agents/tasks/F-22.md`). It changes
no code. Tasks F-28 to F-32 build it.

## The hole it closes

An in-person deal already protects the buyer. Without a scanned handover pass, the MEETUP timer returns
the money at the meetup deadline (`backend/trato/domain/transition.py#_funded_in_person`).

The seller has no such protection. Suppose the seller hands over the item and the buyer never shows the
pass. The timer still refunds the buyer, and the seller loses both the item and the money.

A dispute lets the seller stop that refund before the deadline. The team reads both sides and decides
who gets the held money.

## What a dispute touches

| Piece | Today | With disputes |
|---|---|---|
| `backend/trato/domain/model.py` | actors `BUYER`, `SELLER`, `SYSTEM`. 293 lines | state `Disputed`, three inputs, actor `MEDIATOR`, timer `DISPUTE`, two settlement reasons, five notices |
| `backend/trato/domain/transition.py` | one branch per state. 332 lines, limit 400 | dispatches to a new `transition_disputed.py` |
| `backend/trato/domain/edges.py` | edges as data, `public_status`, `can_hold_money` | eight edges, status `DISPUTED`, money held |
| `backend/trato/adapters/store.py` | in-transaction effects `LedgerPost` and `IndexCharge` | two more effects and two reads |
| `backend/trato/service.py`, `backend/trato/handlers/outbox.py` | one write path, four outbox effects | unchanged |
| `backend/trato/handlers/timers.py` | kinds `PROPOSAL`, `FUNDING`, `MEETUP` | adds `DISPUTE` |
| `backend/trato/handlers/pey_webhook.py` | records a rejected payment in `UNMATCHED#` | unchanged, so `Disputed` must take late funds |
| `backend/trato/handlers/api.py` | `view`, `_receipt`, deal actions | routes to two new handler modules, a dispute block, a receipt section |
| `backend/trato/handlers/accounts_routes.py` | `_proof`, `_account_json`, `_my_deals` | proof reused for rulings, `mediator` and `disputed` flags |
| `backend/trato/config.py`, `backend/trato/handlers/wiring.py` | policy and limits from the environment | dispute windows, the mediator allowlist |
| `backend/trato/ports.py#PhotoStore` | photos of the item | reused unchanged for evidence |
| `infra/stack.py` | routes for deals, photos, auth, and `/me` | route `/mediation/{proxy+}`, `MEDIATOR_ACCOUNT_IDS`, a `config.json` flag |
| `web/app.js` | `SCREENS` by state and role | a `Disputed` screen, a report form, Mediación |
| `backend/trato/ops.py` | state, ledger, late funds | the dispute and the ruling |

The line counts come from `wc -l backend/trato/domain/*.py` on the base of this branch, before F-26.

## Two shapes

### Shape A: `Disputed` is a deal state

The deal owns the dispute. `Disputed` joins `DealState`. Opening, evidence, and the ruling are deal
inputs, and the mediator is a fourth actor.

```python
DealState = ... | Disputed
DealInput = ... | OpenDispute | AddEvidence | Rule
Actor = Literal["BUYER", "SELLER", "SYSTEM", "MEDIATOR"]


def transition(deal: Deal, inp: DealInput, ctx: Ctx) -> Transition: ...  # unchanged


# backend/trato/domain/transition_disputed.py
def open_dispute(deal: Deal, s: FundedInPerson, inp: OpenDispute, ctx: Ctx) -> Transition: ...
def disputed(deal: Deal, s: Disputed, inp: DealInput, ctx: Ctx) -> Transition: ...
```

Every write goes through `service.apply`. The evidence and the mediators' index are in-transaction
effects, like `LedgerPost` and `IndexCharge`. They land in items outside the deal item.

### Shape B: a dispute aggregate beside the deal

The dispute is its own aggregate, as the SRS table `DISPUTES` and the `disputeId` of
`docs/design/deals-domain.md` suggest. It has its own item, version, and pure function.

```python
# backend/trato/disputes/model.py
DisputeStatus = Literal["OPEN", "EVIDENCE_REVIEW", "RESOLVED"]
def dispute_transition(d: Dispute, inp: DisputeInput, ctx: Ctx) -> DisputeTransition: ...

# the deal side, with the input names of deals-domain.md
Disputed(dispute_id: str, funded: Mxn, credited: tuple[str, ...], refunding: tuple[PayoutLeg, ...])
DealInput = ... | DisputeOpened | DisputeResolved
```

Opening writes both items in one transaction, so `store.commit` must write a second aggregate. A
ruling commits on the dispute first. A new outbox effect, `ApplyRuling`, then applies `DisputeResolved`
to the deal.

### The pick is shape A

- **One owner decides the money and its deadline.** In shape B the dispute decides and the deal pays.
  Between the two commits, the dispute records a release while the deal is still `Disputed`, and the
  deal's timer can still refund it. The fix moves the timer into the dispute and sends every outcome
  through the outbox, so every outcome needs two commits.
- **One write path.** Shape A reuses `service.apply`, the version check, the dedupe keys, and the
  one-transaction commit. Shape B adds a second version, a second write path, and a write across two
  items on open.
- **The current enforcers already judge shape A.** Edges as data, the random runs, the exhaustive
  matches, and the one-transaction slice test cover a new state. Shape B needs its own property suite.
- **The gains of shape B come later.** Shape B pays off with several disputes per deal and with courier
  inspection. Neither comes before December 12. Shape A already keeps the case file and the index
  outside the deal item, so a later move to shape B moves only the decision.

This design rejects a third shape, a `dispute` field on `FundedInPerson`. Every branch that moves money
would have to check the field, and no type would stop the MEETUP timer from refunding a disputed deal.
In shape A, `Disputed` holds no meetup deadline, so a MEETUP timer there is a `NoOp`.

Shape A left one more fork, the place of the case file. Evidence in the state would have to be copied into
`Settling` and `Closed` to reach the receipt. Append-only items outlive the dispute with no new fields
on those states. Each item is put only if absent, like a ledger entry, so nobody can edit or delete an
entry. The state keeps one `EvidenceRef` per entry, enough for the caps and the repeat check.

## Who opens a dispute, and until when

- Only the seller opens a dispute, and only in `FundedInPerson`. The pass already protects the buyer,
  and a buyer's dispute would only freeze the buyer's own refund.
- The seller opens it before `meetup_deadline`. After that, `OpenDispute` gets
  `Rejected("MEETUP_OVER")` and the MEETUP timer refunds the buyer.
- A deal has at most one dispute. After the outcome the deal is in `Settling`, which rejects
  `OpenDispute`.
- The deal's frozen policy must hold dispute rules. A deal created before this change has
  `Policy.disputes = None` and gets `DISPUTES_OFF`, because it was signed under rules without disputes.
- The opening carries evidence, as the SRS requires. A statement of 1 to 1,000 characters is required,
  and up to 4 photos are allowed.
- After the opening, each party files more entries in the same form, up to `max_entries` per party with
  the opening included. The default is 3.
- Evidence photos use `PhotoStore` unchanged. The client uploads each photo with `POST /photos`, which
  keeps its limit of 30 per IP per hour. The evidence request names the hashes, and the API seals them
  before the transition, as `POST /deals` does. A hash with no pending copy gets `400 PHOTO_UNKNOWN`.
  `seal` reads the pending copy and `release` deletes it, so a photo sealed before (an item photo, or a
  photo of an earlier entry) has no pending copy. The client therefore uploads every photo of an entry
  just before filing it, even one it sent before. Uploads are content-addressed, so the bytes are
  stored once, and a repeated entry uploads again and then reaches the domain's `NoOp`.
- An entry has at most 4 photos: a new constant beside `MAX_PHOTOS` (6, for `POST /deals`).

## A dispute freezes the refund, not the pass

- The MEETUP timer has no effect. `Disputed` holds no meetup deadline, so a MEETUP timer there is
  `NoOp("STALE_TIMER")`.
- Nothing moves the money by itself before `decide_by`. Only a ruling, the DISPUTE timer at
  `decide_by`, or the scanned pass moves it.
- The pass still works. The buyer can issue a pass and the seller can scan it. A scan releases the
  money with reason `HANDOVER_CONFIRMED`. The buyer can end the dispute this way at any time, and only
  the buyer holds the pass.
- Late funds still go back. A payment that lands during the dispute gets the late-funds post and the
  refund leg of F-26, and its confirm works as in every other state. The dispute never holds a
  stranger's extra payment.
- Both parties see the case file. It has the deadlines and every entry of both sides, with photo links
  that expire after 10 minutes. Each side needs the other's claims to answer them. Neither side sees
  anything new about the other's account.
- Both parties can file entries while the dispute is open, they have entries left, and `decide_by` has
  not passed. Nobody can cancel the deal or withdraw the dispute.

## The team mediates through an allowlist

- A mediator is an account whose id is in `MEDIATOR_ACCOUNT_IDS`, a comma-separated variable on the
  `api` Lambda, and the allowlist pins keys, not accounts and not credential ids. Each entry is
  `<accountId>:<fingerprint>`, and an account may appear with several fingerprints. The fingerprint is the
  base64url of the SHA-256 of the stored public key's bytes, 43 characters. One function,
  `config.py#key_fingerprint`, computes it for the ruling check, `GET /me` and `POST /dev/mediator`. A human
  sets the list at deploy time with `cdk deploy -c mediators=<accountId>:<fingerprint>,...`. A mediator
  account is created with a passkey. Each team member reads their account id and key fingerprint from Cuenta,
  that is `GET /me`, in `account.id` and `account.credentials[].fingerprint`.
- A ruling passes only when its proof is an assertion by a stored passkey of that same account whose
  fingerprint is pinned. `_rule` takes the stored credential that `_proof` verified the assertion against and
  compares its fingerprint with the account's pinned set. A password proof, or a key that is not pinned, gets
  `403 PASSKEY_REQUIRED` and the deal stays `Disputed`. A credential id is not trusted: the authenticator
  chooses it, and `/me/devices/verify` accepts a password proof. So a thief who has the password or the
  mailbox can remove the pinned passkey and register his own key under the same id, and it still rules
  nothing, because its public key has another fingerprint. Only the mediator's own device can rule.
- A password reset or an email removal can drop a pinned passkey from the account. The mediator then rules
  nothing until the team pins the new key's fingerprint and deploys again. That fails closed.
- An account id and a fingerprint are not secrets. They open nothing without the private key. For a
  device-bound passkey that key never leaves her device. The server cannot tell a synced passkey (Apple or
  Google) from a device-bound one, and a synced passkey also trusts the mediator's Apple or Google account.
  Use a device-bound key for mediators. The list comes in at deploy time and never enters the repo, so
  `infra/tests/test_stack.py#test_no_secret_value_is_in_the_template` stays true.
- `backend/trato/config.py` parses the list at the boundary, like `parse_max_amount`. Each account id must
  have the shape of `secrets.token_urlsafe(16)`, 22 URL-safe characters, and each fingerprint must decode
  to exactly 32 bytes and re-encode to itself (43 base64url characters), so a placeholder or
  a typo in the last character is refused. A bad entry fails `cdk synth` and the cold start, and the message names where to
  read a fingerprint.
- An empty list means that nobody can decide. Then `POST /deals/<id>/dispute` answers
  `409 DISPUTES_OFF`, and `config.json` says `"disputes": false`, so the web hides the report button.
  The route checks the list on every request, so a deal created while the list had mediators cannot be
  disputed after a deploy empties it. The deal's own policy rule stays as well. If a deploy removes every
  mediator, the open disputes lapse into refunds.
- A mediator finds open disputes at `GET /mediation/disputes`. The route reads the index `DISPUTES`. It
  lists open cases first, soonest `decideBy` first, then resolved cases, newest first. Each item says
  whether the buyer answered and whether a release is allowed yet. The web groups the list like the SRS
  kanban: "Esperando respuesta", "Lista para decidir", and "Resueltas".
- A mediator reads one case at `GET /mediation/disputes/<dealId>`. The case view has the title, the
  amount, the terms hash, the sealed item photos, the event timeline with roles and times, and both
  sides' entries side by side.
- The case view shows nothing else about either account. It has no party token or token hash, no
  invite, no account id, no email, no display name, no CoDi charge, no pey id, and no pass hash. A
  separate function, `mediator_view`, builds it, so `view` keeps its rules for parties.
- A mediator cannot rule on a deal linked to their own account. The check reads `store.load_accounts`
  and answers `403 OWN_DEAL`.

## A ruling releases or refunds the whole amount

- `Rule(outcome, mediator, note)` has two outcomes. `RELEASE` pays the whole held amount to the seller,
  and `REFUND` returns it to the buyer.
- A split is out. An in-person dispute asks one question with a yes-or-no answer: did the buyer get the
  item? With a split on offer, a mediator can split the difference, and a split pays half to whoever
  lied.
  `_settle` already pays two legs, so a split later costs an amount field, its checks, and copy, but no
  ledger work.
- The note is required, with 1 to 1,000 characters, and both parties read it. `Ruling` keeps the
  outcome, the mediator id, the note, and the time inside the deal's `Settlement`.
- A mediator can release only after the buyer answered or `answer_by` passed, so nobody loses before
  they could answer. A refund has no such wait, because it goes against the seller, who already spoke.
  A mediator can end a stalling dispute at once.
- A ruling at or after `decide_by` gets `Rejected("DISPUTE_OVER")`. The domain compares `ctx.now` with
  its own `decide_by`, so a late timer never changes the answer.
- The receipt of F-20 gains a dispute section for a `Closed` deal. It says when the seller opened the
  dispute, how many entries each side filed, and how it ended: `RULING`, `LAPSED`, or `HANDOVER`. A
  ruling adds its outcome, note, and time. The receipt shows no mediator id, because it holds no
  account ids. The mediator id stays in the deal state and in the ops report.

## No ruling by the deadline means a refund

`decide_by` is the later of `meetup_deadline` and `opened_at + decision_ms`, and `decision_ms` is 48
hours by default. The journeys promise a final ruling within 48 hours. The later-of rule means that a
dispute never refunds sooner than the deal would have. When the DISPUTE timer fires at or after
`decide_by`, the deal settles to the buyer with reason `DISPUTE_LAPSED`.

The default is the refund for four reasons:

- It is what the deal would have done without the dispute. A dispute that nobody decides changes
  nothing, so a dispute opened to stall buys at most 48 hours past the meetup deadline and wins nothing.
- The money goes back to whoever paid it, so the default never pays a possible scammer.
- A release by default would let a dishonest seller open a dispute on every deal and get paid whenever
  the team is slow. The product exists to stop that fraud.
- A dispute frozen until someone acts would hold a stranger's money with no end date. No regulator or
  judge would accept that wait.

The cost is real. An honest seller whose dispute nobody reads in time loses, as every seller does
today. The team's promise to rule inside the window protects that seller.

## Abuse and what stops it

- **Disputes opened to stall.** Only the seller opens one, once per deal, before the meetup deadline.
  Without a ruling the deal makes the refund it would have made anyway, at most 48 hours late. A
  mediator can refund at once.
- **Evidence spam.** Each party files at most 3 entries per dispute, each with at most 1,000 characters
  and 4 photos. Uploads keep their limit of 30 photos per IP per hour, and the API stage throttle still
  applies. Only the deal's parties can file. A repeated entry counts once, because the domain compares
  content digests.
- **A mediator account taken over.** Each of these limits holds:
  - The allowlist changes only with a deploy, so a thief cannot add an account.
  - Each ruling carries a passkey assertion in the same request, checked by the existing `_proof`, and
    the key's fingerprint must be pinned for that account. A password proof or an unpinned key gets
    `403 PASSKEY_REQUIRED`, so a stolen session, a phished password, a reset through the mailbox and a
    key the thief adds later, even under the pinned credential id, cannot rule. Only the mediator's own device can.
  - A ruling picks only which party of the deal gets the held amount. It sets no amount and no
    destination.
  - A release needs the buyer's answer or `answer_by` passed, so a thief cannot release a fresh dispute
    at once.
  - A mediator rules at most 20 times per clock hour, counted in `RATE#` rows by the helper that limits
    photo uploads. The count comes after the proof of a pinned passkey, so a thief cannot burn the owner's
    budget.
  - Each ruling records the mediator id, the note, and the time in the deal and its event log, and both
    parties get a notice. The team drops the account with a deploy, and its owner recovers it per
    `docs/design/account-recovery.md`.

Two limits remain. A mediator who holds a party's capability token without a linked account, or who has
a second account, passes the `OWN_DEAL` check, because a token is a capability, not an identity. Only an
audit of the rulings catches it. A stolen mediator session can read case
files, because reading needs no proof.

## Domain types

All new types go in `model.py`. The codec looks up classes by name in two modules, `model` and
`ledger` (`backend/trato/codec.py#_CLASSES`). A new class name must not repeat a name in either module.
`ledger.Entry` exists, so the state calls an entry an `EvidenceRef`.

```python
TimerKind = Literal["PROPOSAL", "FUNDING", "MEETUP", "DISPUTE"]
Actor = Literal["BUYER", "SELLER", "SYSTEM", "MEDIATOR"]
Outcome = Literal["RELEASE", "REFUND"]
SettlementReason = Literal[..., "DISPUTE_RULING", "DISPUTE_LAPSED"]
NotifyTemplate = Literal[..., "DISPUTE_OPENED", "DISPUTE_EVIDENCE", "RULED_RELEASE", "RULED_REFUND", "DISPUTE_LAPSED"]
RejectCode = Literal[..., "DISPUTES_OFF", "MEETUP_OVER", "EVIDENCE_LIMIT", "AWAITING_ANSWER", "DISPUTE_OVER"]


@dataclass(frozen=True, slots=True)
class DisputeRules:
	answer_ms: int  # the buyer's time to answer before a release can go against them
	decision_ms: int  # decide_by = max(meetup_deadline, opened_at + decision_ms)
	max_entries: int  # per party, the opening included


class Policy:
	...
	disputes: DisputeRules | None = None  # None: signed before disputes existed


@dataclass(frozen=True, slots=True)
class EvidenceRef:
	by: Party
	digest: str  # sha256 of the canonical JSON of the statement and the photos


@dataclass(frozen=True, slots=True)
class Disputed:
	funded: Mxn
	opened_at: int
	answer_by: int
	decide_by: int
	entries: tuple[EvidenceRef, ...]  # entries[0] is the seller's opening
	pass_hash: str | None  # carried from FundedInPerson
	credited: tuple[str, ...]
	refunding: tuple[PayoutLeg, ...] = ()  # F-26


@dataclass(frozen=True, slots=True)
class Ruling:
	outcome: Outcome
	mediator: str  # account id, shown in the ops report and never to the parties
	note: str
	at: int


class Settlement:
	...
	ruling: Ruling | None = None
	# __post_init__ raises unless ruling is set exactly when reason is DISPUTE_RULING
	# and its outcome matches the amounts, the way LedgerTx refuses to exist unbalanced.


# inputs
OpenDispute(statement: str, photos: tuple[str, ...])
AddEvidence(statement: str, photos: tuple[str, ...])
Rule(outcome: Outcome, mediator: str, note: str)

# in-transaction effects
FileEvidence(by: Party, statement: str, photos: tuple[str, ...], at: int)  # item DEAL#<id> CASE#<ver>#<n>
IndexDispute(opened_at: int)  # item DISPUTES <opened_at>#<deal id>
InTxEffect = LedgerPost | IndexCharge | FileEvidence | IndexDispute
```

`default_policy(hour_ms)` sets `DisputeRules(24 * hour_ms, 48 * hour_ms, 3)`. The SRS gives a party 24
hours to answer a claim, and the journeys promise a ruling within 48 hours. With `DEMO_HOUR_MS`, the
demo windows are 24 and 48 minutes. The API parses statements and photos at the boundary, so the domain
trusts their shape and checks only the rules that depend on the state.

Adding `MEDIATOR` to `Actor` makes pyright fail wherever the code turns an actor into a party by
excluding only `SYSTEM`. A prototype on the base of this branch ran pyright over `backend/` and found
three errors, all in `_proposed`: `Signature` for `Sign`, and `Cancelled` and `_other` for `Cancel`.
Each must refuse `MEDIATOR` too. The other actor checks name one party, so they already refuse a
mediator.

## Transitions

| From | Input | Actor and guard | To | Effects | Event |
|---|---|---|---|---|---|
| `FundedInPerson` | `OpenDispute` | `SELLER`, policy has `disputes`, `now < meetup_deadline` | `Disputed` | `FileEvidence`, `IndexDispute`, `ScheduleTimer("DISPUTE", decide_by)`, `Notify("BUYER", "DISPUTE_OPENED")` | `DisputeOpened` |
| `Disputed` | `AddEvidence` | a party, `now < decide_by`, entries left, a new digest or else `NoOp` | `Disputed` | `FileEvidence`, `Notify(<other party>, "DISPUTE_EVIDENCE")` | `EvidenceAdded` |
| `Disputed` | `Rule` | `MEDIATOR`, `now < decide_by`. A release also needs `now >= answer_by` or a buyer entry | `Settling` | settlement post and leg, `RULED_RELEASE` or `RULED_REFUND` to both parties | `DisputeRuled` |
| `Disputed` | `TimerFired("DISPUTE")` | `now >= decide_by`, or else `NoOp` | `Settling` | refund post and leg, `DISPUTE_LAPSED` to both parties | `DisputeLapsed` |
| `Disputed` | `IssueHandoverPass` | `BUYER` | `Disputed` | none | `PassIssued` |
| `Disputed` | `ConfirmHandover` | `SELLER`, the pass matches | `Settling` | as from `FundedInPerson` | `Settling` |
| `Disputed` | `ChargeSettled` | a new transaction id | `Disputed` | the late-funds post and the refund leg of F-26 | `LateFundsRecorded` |
| `Disputed` | `PayoutConfirmed` | a pending late leg, or else `NoOp` | `Disputed` | the `LATE_REFUND` post of F-26 | as in F-26 |

`Disputed` rejects `Propose`, `Sign`, `Cancel`, and `ChargeIssued`. A repeated `OpenDispute` with the
opening's digest is `NoOp("DUPLICATE_FACT")`, and any other `OpenDispute` is rejected. Every other state
rejects the three new inputs, and the exhaustive matches make each branch list them. A DISPUTE timer
outside `Disputed` is a `NoOp`, as a timer of the wrong kind already is.

Each new edge goes into `backend/trato/domain/edges.py#TRANSITION_EDGES` and into the state machine of
`docs/hackathon/ARCHITECTURE.md`. `public_status(Disputed)` is `DISPUTED`, the SRS word.
`can_hold_money(Disputed)` is true, so nobody can hide a disputed deal.

## Ledger and settlement

- Opening posts nothing. The hold keeps the whole funded amount during the dispute.
- A ruling posts `DISPUTE_RULING` from `liability:hold:<deal>` to the winner's
  `liability:payable:<party>:<deal>`. A lapse posts `DISPUTE_LAPSED` to the buyer's payable. The fee is
  zero in both, as in every settlement today.
- `_settle` names the legs as today, `<deal>:<reason>:<party>`. The ids are deterministic, so a retried
  fact or payout cannot pay twice. `PAYOUT` follows each `PayoutConfirmed` with no change.
- `Disputed` hands `credited` and `refunding` to `Settling`, the way F-26 carries them through every
  settlement.
- Today `_settle` picks the notice by reason, `RELEASED` for `HANDOVER_CONFIRMED` and `REFUNDED` for the
  rest. A release by ruling would then send `REFUNDED`. Replace that test with one exhaustive `match`
  over `SettlementReason`, so pyright fails until each new reason has a notice.

## Where the code goes

- `backend/trato/domain/settle.py` is new. It takes `_settle` and `_late_funds` from `transition.py`
  unchanged. Both transition modules call them, and a shared module avoids an import cycle.
- `backend/trato/domain/transition_disputed.py` is new. It holds `open_dispute`, `disputed`, and the
  digest function. `tools/domain_purity.py` names this file pattern when it refuses a domain file over
  400 lines.
- `transition.py` only dispatches, with `case Disputed()` in `transition` and `case OpenDispute()` in
  `_funded_in_person`.
- `model.py` grows by about 90 lines, an estimate. If it would pass 400, move the dispute types to a
  module of their own and add that module to `_CLASSES` in the same commit.
- `backend/trato/handlers/disputes.py` is new and holds the party routes.
  `backend/trato/handlers/mediation.py` is new and holds the mediator routes and `mediator_view`.
  `api.py` routes to both.

## Storage

| pk | sk | Holds | Written by |
|---|---|---|---|
| `DEAL#<id>` | `META` | `Disputed` in `data`, `Policy.disputes`, `Settlement.ruling` | every transition, as today |
| `DEAL#<id>` | `CASE#<ver>#<n>` | `by`, `statement`, `photos`, `at` | `FileEvidence`, put only if absent |
| `DISPUTES` | `<openedAt>#<dealId>` | `dealId` | `IndexDispute`, put only if absent |

- `openedAt` is epoch milliseconds padded to 13 digits, so the sort key orders cases by time. Nobody
  deletes an index item. The deal's state says whether its case is open.
- `DealStore` gains `case_file(deal_id)` and `disputes()`, newest first.
- The outbox stream passes only `OUTBOX#` inserts, so the new items never reach the outbox.
- A deal stored before this change still decodes, because `Policy.disputes` and `Settlement.ruling`
  default to `None`. A test decodes a deal JSON written by `main` to prove it.
- `view` already reads the event log on every request. It reads the case file only when the log has
  `DisputeOpened`, so a deal without a dispute costs no extra query.
- One `DISPUTES` partition holds every case. A hackathon load fits in it. A busy service would use a
  global secondary index.

## API

Party routes accept the party token or a linked session through `viewer`, like every deal action.

| Route | Body | Returns |
|---|---|---|
| `POST /deals/<id>/dispute` | `{statement, photos}` | `200` and the view. `400 EVIDENCE_INVALID` or `PHOTO_UNKNOWN`. `409 DISPUTES_OFF` (also when no mediator is listed), `MEETUP_OVER`, `WRONG_ACTOR`, or `NOT_ACCEPTED_IN_STATE` |
| `POST /deals/<id>/evidence` | `{statement, photos}` | `200` and the view. `400` as above. `409 EVIDENCE_LIMIT`, `DISPUTE_OVER`, or `NOT_ACCEPTED_IN_STATE` |
| `GET /deals/<id>` | | for parties, adds `dispute: {openedAt, answerBy, decideBy, left, entries: [{by, at, statement, photos: [{sha256, url}]}]}` and `settlement.ruling: {outcome, note, at}` |

Mediator routes accept the `X-Trato-Session` of an allowlisted account. A request without a session gets
`401`, and any other account gets `403 NOT_MEDIATOR`.

| Route | Body | Returns |
|---|---|---|
| `GET /mediation/disputes` | | `{disputes: [{dealId, title, amount, state, openedAt, answerBy, decideBy, answered, ready}]}` |
| `GET /mediation/disputes/<dealId>` | | the case view |
| `POST /mediation/disputes/<dealId>/rule` | `{outcome, note, proof}` | `200` and the case view. `403 OWN_DEAL`, `PROOF_REQUIRED`, `PROOF_INVALID`, or `PASSKEY_REQUIRED` (a password or a key whose fingerprint is not pinned). `409 AWAITING_ANSWER`, `DISPUTE_OVER`, or `NOT_ACCEPTED_IN_STATE`. `429` |
| `GET /me` | | `account.mediator: true` for an allowlisted account; each `account.credentials[]` has `fingerprint` and `pinned` (is it pinned for this account) |
| `GET /me/deals` | | each deal gains `disputed`, true when its event log has `DisputeOpened` |

`infra/stack.py` adds `GET` and `POST /mediation/{proxy+}` on the `api` Lambda, the variable
`MEDIATOR_ACCOUNT_IDS`, and `disputes` in `config.json`. `backend/tests/dev_server.py` adds
`POST /dev/mediator`, which makes the signed-in account a mediator in the dev server only, like
`POST /dev/pay/<dealId>`.

## Screens

All copy follows section 8 of `design/README.md`. The manual already has the "En disputa" padlock,
orange with worried brows, and its badge.

- **Seller, scan screen.** Under the scanner, **Reportar un problema** opens a form while
  `config.disputes` is true and the meetup deadline is ahead. The form asks "¿Qué pasó?" with text and
  up to 4 photos. Above its button the form says "El dinero se queda guardado mientras el equipo revisa.
  Si nadie decide antes del <fecha>, regresa a quien compra." The button is **Pedir revisión**.
- **Both parties, `Disputed`.** The screen shows the padlock and the badge, the line "Algo no cuadra. Lo
  revisamos juntos.", both deadlines, and every entry of both sides in time order. **Agregar evidencia**
  stays while the party has entries left.
- **Buyer, `Disputed`.** The screen says "Te toca responder" until the buyer's first answer. The pass
  stays, with the line "Si ya tienes el artículo, muéstrale tu QR y el dinero se libera a quien vende."
  and **Ya lo tengo, mostrar QR**.
- **Inicio and Historial.** `TOCA` tells the buyer "Te toca responder" until they answer. `WAITING` says
  "En revisión". `MONEY_STATES` gains `Disputed`. The movement labels gain the two new reasons.
- **Cuenta.** The reputation counts released deals with `disputed` false, so the label "tratos cerrados
  sin disputa" stays true. Today it counts every `RELEASED` deal.
- **Mediación.** It appears only when `GET /me` says `mediator: true`. `#/mediacion` shows the three
  groups. `#/mediacion/<dealId>` shows the case and two choices, **Liberar a quien vende** and
  **Devolver a quien compra**. A required note follows, with the line "Ambas partes leerán este
  motivo", and then the passkey prompt.
- **Settled screens and the receipt.** A ruling shows the decision and its note instead of the "¡Trato
  hecho!" celebration. A lapse says "Nadie decidió a tiempo. El dinero regresó a quien compra, como
  dicen las reglas." The seller's refund heading "El trato se canceló" must not appear for either. In
  `web/app.js`, `howItEnded` decides "released" by `reason === "HANDOVER_CONFIRMED"`, so a release by
  ruling would print a refund of $0.00. Decide by `toSeller` instead.

## Notices

F-22's `backend/trato/notices.py` maps each `NotifyTemplate` to a mail in one `match`, so pyright fails
until each new template has copy. A mail carries what F-22 allows: the title, the amount, what happened,
what to do next, and the link. It never carries a statement, a note, or a photo. The app shows those.

| Template | To | Sent when |
|---|---|---|
| `DISPUTE_OPENED` | the buyer | the seller opens a dispute |
| `DISPUTE_EVIDENCE` | the other party | a party files an entry after the opening |
| `RULED_RELEASE` | both parties | a mediator releases |
| `RULED_REFUND` | both parties | a mediator refunds |
| `DISPUTE_LAPSED` | both parties | the DISPUTE timer refunds |

The opening mail tells the buyer what to do: "Quien vende dice que te entregó el artículo. Cuéntanos tu
versión en la app. Si ya lo tienes, muéstrale tu QR."

## Test plan

### Domain, in a new `backend/tests/test_disputes.py`

- One test per row of the transitions table, and one per rejection.
- The MEETUP timer is a `NoOp` during a dispute.
- The DISPUTE timer is a `NoOp` before `decide_by` and refunds at it. `decide_by` is never before
  `meetup_deadline`.
- A release before `answer_by` fails unless the buyer answered. A refund passes at once.
- A ruling or an entry at `decide_by` fails. A repeated entry is a `NoOp`.
- `MEDIATOR` cannot sign, cancel, issue a pass, scan a pass, or file an entry.
- A `Settlement` with a mismatched ruling raises.
- A deal JSON written by `main` decodes, and its `OpenDispute` gets `DISPUTES_OFF`.

### Properties, in a new `backend/tests/test_dispute_properties.py`

`backend/tests/test_properties.py` exists on `main`, so the judge guard keeps workers out of it. The new
file runs random sequences from a funded deal with the new inputs and the `MEDIATOR` actor.

- Every invariant of the old runner holds.
- Each hold settles at most once, counted over every value of `SettlementReason`. The old file's
  hard-coded `SETTLE_REASONS` misses the new reasons, and its runs never reach `Disputed`.
- The hold equals the deal amount during a dispute.
- `Disputed` reaches `Settling` only by a mediator's ruling inside its window, by the DISPUTE timer at or
  after `decide_by`, or by the scanned pass.
- Every `DISPUTE_RULING` settlement carries its ruling.

### Slice, in a new `backend/tests/test_disputes_slice.py`

The tests run on moto and FakePey through `backend/tests/conftest.py`.

- Open, answer, rule, drain the outbox, and read `Closed` with the ruling in the receipt.
- The lapse refunds through `trato.handlers.timers.handler`, so a missing `DISPUTE` entry in its
  `_KINDS` fails the test.
- A ruling fails without a session, for a non-mediator, for a mediator linked to the deal, without a
  proof, with a password proof, and past the hourly limit.
- The mediator responses contain none of the parties' tokens, token hashes, account ids, emails, or
  display names. The test searches the serialized JSON for each known value.
- An entry after the ruling gets `409`.
- A payment during the dispute goes back to the buyer, and the dispute still resolves.
- A ruling and the DISPUTE timer against the same version end in one settlement.
- An empty allowlist gives `DISPUTES_OFF`.

### Infra, in a new `infra/tests/test_stack_disputes.py`

`test_the_slice_routes_exist` asks each feature to test its own routes.

- `GET` and `POST /mediation/{proxy+}` proxy to the `api` Lambda.
- The `mediators` context reaches `MEDIATOR_ACCOUNT_IDS` and `config.json`.

### Browser, in a new `backend/tests/ui_checks/ui_dispute.py`

The check drives a seller, a buyer, and a mediator who has a virtual passkey. The seller reports, the
buyer answers, and the mediator releases. Both parties see the outcome and the receipt, and Cuenta keeps
the seller's reputation at 0. A `dispute` journey in `.claude/skills/verify/drive.py` and its row in
`.claude/skills/verify/features/README.md` are judge files, so the PM adds them.

## Build order

Each task ends in a check that passes on its own. Sizes follow `docs/hackathon/PLAN.md` and are
estimates.

| Task | Zone | Size | Scope | After | Proof |
|---|---|---|---|---|---|
| F-28 | red | L | Domain and store. The first commit moves `_settle` and `_late_funds` to `domain/settle.py` with no change in behavior. Then the types, `transition_disputed.py`, the edges, the status, the policy rules, the two store effects and reads, `"DISPUTE"` in `handlers/timers.py#_KINDS`, the notice copy, `_late_funds` widened to take `Disputed`, and in `docs/hackathon/ARCHITECTURE.md` the new edges plus edits to its existing rows (the `Disputed` "not built" row, Property 5, the divergences table) | F-26 and F-22 merged | `test_disputes.py`, `test_dispute_properties.py`, the decode test, a `test_disputes_slice.py` that fires the lapse through `timers.handler`, `pnpm check:full` |
| F-29 | green | M | Party API. `dispute` and `evidence` added to `api.py#_ACTION`, the two routes with photo sealing, the view block, the receipt section, the `disputed` flag, and the ops report | F-28 | party slice tests in `test_disputes_slice.py`, `pnpm check:full` |
| F-30 | red | M | Mediator API. The allowlist parser, `/mediation/*`, `mediator_view`, the ruling with a passkey proof, `OWN_DEAL`, the hourly limit, the `mediator` flag, the CDK route and variables, and `POST /dev/mediator` in `backend/tests/dev_server.py` (a judge file: the brief authorizes that edit) | F-28, beside F-29 | mediator slice tests, `infra/tests/test_stack_disputes.py`, `pnpm check:full` |
| F-31 | green | M | Party screens, settled and receipt copy, and the reputation fix | F-29 | the party steps of `ui_dispute.py`, `pnpm check:fast` |
| F-32 | green | M | Mediación screens, and the `dispute` journey in `.claude/skills/verify/drive.py` (a judge file: the brief authorizes that edit, as F-21 and F-24 did) | F-30 and F-31 | all of `ui_dispute.py`, `drive.py dispute`, `pnpm check:fast` |

F-30 is red because it decides who may move held money. F-29 and F-30 each add a line to
`api.py#_route`, and F-31 and F-32 both edit `web/app.js`. In each pair, the task that merges second
rebases on the first.

Three steps stay with the humans:

- Create each mediator account with a passkey, and read its account id and key fingerprint from Cuenta
  (`GET /me`, `account.credentials[].fingerprint`).
- Deploy with `-c mediators=<accountId>:<fingerprint>,...`, one entry per pinned key. After a password reset
  or an email removal that dropped a pinned passkey, pin the new key and deploy again.
- After the deploy, sign in and check in `GET /me` that the passkey you rule with shows `pinned: true`. A
  credential `id` has the same shape as a fingerprint and passes the parser, but it shows `pinned: false`.
- Name dispute evidence in the privacy notice, which the app does not have yet.

The lead amended this table, the photo rule, and the human steps after an independent fact-check of
commit 7b0d421 found no false claim about the code and these gaps.

## Divergences from the long-term spec

`docs/design/deals-domain.md` stays the long-term spec. F-28 adds these rows to the table of deliberate
divergences in `docs/hackathon/ARCHITECTURE.md`.

| `docs/design/deals-domain.md` | This design | Why |
|---|---|---|
| `Disputed` has `holdId`, `disputeId`, and `frozenFrom`, and no deadline | `Disputed` has `answer_by` and `decide_by`, and no dispute id | The deal holds its one dispute. With a deadline, the team never holds a stranger's money without end. |
| `DisputeOpened` and `DisputeResolved` arrive from a dispute module | `OpenDispute`, `AddEvidence`, and `Rule` are deal inputs | In shape A the deal owns the decision. |
| Property 5 says that only `DisputeResolved` leads to `Settling` | A ruling, the lapse, or the scanned pass leads to `Settling` | The pass is the buyer's consent, and the lapse is the default outcome. |
| `frozenFrom` is `FundedInPerson`, `InTransit`, or `Inspecting` | Only `FundedInPerson` | Courier delivery is not built. |

## Out of scope for December 12

- Disputes on courier deals, and disputes that the buyer opens.
- Split rulings.
- A chat between the parties and the mediator, and a mediator's request for specific evidence.
- Video evidence and image moderation.
- Mail to the team when a dispute opens, and tracking of the 4-hour first response that the journeys
  promise.
- Assignment of a case to one mediator, and kanban columns that a mediator moves by hand.
- Appeals, a reopened dispute, and any dispute after the release.
- Arbitration fees, reputation beyond the count in Cuenta, and rules for returning the item.

## Open decisions

These defaults hold until the owner decides.

- **Judges and the mediator role.** The default is no public mediator login. The video shows the
  mediator screens, and a live demo shows them on request. A shared login would let any visitor rule any open dispute, other
  judges' tests included, and it could not use a passkey. The test instructions say that the team rules
  on disputes during judging and that a dispute nobody decides returns the money.
- **Who mediates during judging, December 12 to 14.** Two team members, each with a passkey account,
  check the queue at set times every day. Their account ids go into `-c mediators=` before the delivery
  deploy. In the demo the windows are 24 and 48 minutes, so a judge's dispute ends within an hour either
  way.
