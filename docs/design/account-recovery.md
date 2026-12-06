# Account recovery (B-3)

Builds on `docs/design/accounts.md` and `docs/design/email-accounts-and-hiding.md`; where they differ,
this file wins. Everything else in them (no enumeration, one mail per request, same answers) stays.

## Threat

1. A thief who held a session for a moment, or knew the password, plants his own passkey. The reset
   ended sessions but not passkeys, and nothing could list or remove one: he kept the account.
2. A login in flight while the owner resets wrote its session after the reset ended sessions.
3. A stranger who only knows the email spent the shared budgets: 3 `forgot` plus 5 wrong codes killed
   the code in the owner's inbox and gave her `429`; 5 wrong passwords gave her right password `429`.
4. A cloned authenticator could reset its sign count to 0; `contraseña123` passed as uncommon.
5. (review of round 2) A thief with a fresh session on a passkey-only account linked his own email and reset
   through his own mailbox: the reset removed every passkey and the owner was out for good. His pending
   `/me/email` record outlived her cleanup; his `/me/devices/verify` racing her reset appended his passkey
   after the reset cleared the list; and two to four IPs still burned the 6-digit reset code, the reset mail
   budget and the global wrong-code cap before her right code was compared.
6. (review of round 3) Round 3 trusted a session issued in the last 5 minutes. A stolen session is fresh: with it
   alone a thief changed or removed the email, or added a passkey and then removed the email, and the owner had no
   way back. A change of email recomputed `emailKeeps`, so a planted passkey counted as older than the new email.
   Reset and email verify issued their session at the epoch read after their write, not the one they wrote.
7. (review of round 4) Removing the email cleared `emailKeeps` but kept every passkey, so the next first email
   counted a planted passkey as older. The owner who dropped a stolen mailbox with her older passkey (the designed
   escape) left the thief's passkey in; he linked his own email and removed hers. Strangers registering her address
   from four IPs also spent the budget of her change and removal links.
8. (review of round 5) `emailKeeps` held credential ids, and the authenticator picks the id. A thief with only the
   password removed the owner's older passkey and registered his own key under its id: it counted as older than the
   email, survived her reset and dropped her email without the mailbox. Dropping the email with a passkey wrote back
   the passkey list read before the proof bumped its sign count. A password holder spent her link budget past her reset.
9. (review of round 6) Reset links were bound to the session epoch, and a password holder rotates it at will (add a
   throwaway passkey with a password proof, remove it). One rotation killed every link in her inbox; with the inbox's
   10 reset mails spent, her `forgot` sent nothing, and he repeated it every hour. The premise that failed: "anything
   that rotates the session epoch may also kill reset links". A reset also wrote back the passkey list it read, so a
   sign-in between its read and its write lost its sign count.

## Rules

- **Step-up proof, per request.** A session alone never changes how anyone gets in, however new it is. Adding
  a passkey (`/me/devices/verify`), removing one, adding an email, and changing or removing the email each carry
  `proof` in the same request: `{password}` (the account's current one) or `{challengeId, credential}`, an
  assertion of a passkey the account already holds, over a challenge from `/auth/login/options`. Without it
  `403 PROOF_REQUIRED`; a wrong one `403 PROOF_INVALID`. Password proofs count 5 per session per 15 minutes, so
  a stranger (who has none of her sessions) spends nothing of the owner's.
- **The current mailbox confirms.** Changing or removing an existing email only mails a link
  `#/correo/<token>` to the current address (32 random bytes, only its SHA-256 stored, 1 hour, one use, bound to
  the epoch of the session that asked). `POST /auth/email/confirm {token}` then removes the email, or starts the
  code check of the new address. A thief with the password but not the mailbox cannot move or drop the email;
  the owner evicts him with a reset, which removes his passkey (below).
- **Account epoch.** `ACCOUNT#<id>/META` holds a random `epoch`; every session row stores the epoch
  the sign-in read *before* checking the password or passkey. A session whose epoch differs from the
  account's is refused, so a sign-in that started before a reset dies even if it is written after.
  A password sign-in also writes its session with a condition that `passwordHash` is still the hash
  it checked.
- **Reset is recovery, through a link.** `forgot` mails a one-time link `#/restablecer/<token>` (32 random
  bytes; only its SHA-256 is stored, 1 hour, one use). Nothing to guess, so there is no wrong-code limit and a
  stranger has nothing to burn: every link a stranger or a password thief triggers lands in the owner's inbox and
  works. A link is bound to the mailbox, not to the session epoch: to the email it was sent to and the account's
  `recovery` generation, which only actions that prove the mailbox move (a reset, a change of email confirmed by the
  new address's code, a removal of the email). Passkey adds and removals, password proofs and sign-ins rotate the
  session epoch but never kill a reset link, so a password thief cannot strand her (threat 9). Once any link is
  used, or the email is changed or removed, every other link is dead; the generation is fresh each time, so a link
  stays dead even if its address comes back. The reset sets the new password, a new epoch and generation, ends every
  session, and
  removes **only the passkeys registered after the first email was linked** (`emailKeeps` lists the passkeys the
  account had when an email was linked to an account without one). A change of email inherits `emailKeeps`
  as it is, never recomputed, so a passkey planted before the change still counts as newer. A thief who links
  his own email and resets through it cannot remove the owner's older passkeys. It removes only the dropped entries,
  each by its place and id (passkey count unchanged since the read); the kept ones are not written back, so a sign
  count stored by a sign-in in between stays.
- **`emailKeeps` names keys that still exist and were registered before the email.** An id alone is not trusted:
  the authenticator chooses it, so anyone can register a new key under the id of a removed one. Removing a passkey
  removes its id from `emailKeeps` in the same conditional write, and adding a passkey is conditional on its id not
  being listed there. So no id in `emailKeeps` can ever belong to a key other than the one the email found.
- **Removing the email removes what is newer than it.** Dropping the email removes every passkey not in
  `emailKeeps`, in the same conditional write (epoch and passkey count unchanged since the read), exactly as a reset
  does, and rotates the epoch. Every passkey left is then older than any email the account had, so the next first
  email recomputing `emailKeeps` from all current passkeys is consistent: a planted passkey cannot outlive the email
  it was planted under. The write removes only the dropped entries, each by its place and id; the kept ones are not
  written back, so the sign count the proof just stored stays. An account whose passkeys are all newer than its email (it started with the email) cannot
  drop it: `409 LAST_ACCESS`, which says the email is how the account is recovered, that its passkeys came after
  it and would leave with it, and points to "Cambiar correo" to use another address.
- **A session at the epoch it was proven in.** Reset, email verify and passkey removal issue their session at
  the epoch their own conditional write set (or, for verify of a new email, checked), never at one read after
  it, so the owner rotating the epoch in between kills it.
- **Epoch-bound work.** Every pending `/me/email` record and every `/me/devices` challenge stores the epoch of
  the session that made it; verify refuses it once the epoch moved (a reset, a removed passkey or email
  cancels them). `/me/devices/verify` adds the passkey only while the epoch is still the one its session was
  checked against, so an add racing a reset loses. Removing a passkey or the email is conditional on the
  epoch it read and rotates it, so two removals racing cannot both pass the last-way-in check.
- **Email in Cuenta.** Cuenta shows the linked email (masked) and when it was confirmed.
  `POST /me/email/remove {proof}` mails the link (`409 LAST_ACCESS` with no passkey older than the email); confirming
  removes the email, its password and the passkeys newer than it. Cuenta says so before the proof is asked. `POST /me/email/change {email, password, proof}` mails the link; confirming mails a code to
  the new address, whose verify replaces the old one. Both rotate the epoch when they take effect.
- **List and remove.** `GET /me/devices` lists passkeys; `POST /me/devices/remove {id, proof}`
  removes one, rotates the epoch (every other device is signed out) and returns a new session for
  this device. The last way in (the only passkey of an account without email) cannot be removed (`409`).
- **Login limits per device.** A successful password sign-in returns a `device` token (stored as
  SHA-256 in `DEVICE#`, bound to the account and its epoch). A login that sends a valid one for that
  account is counted on that device (5 failures / 15 min), not on the email, so strangers' failures
  never lock out the owner's known phone. Without one, the existing 5 per email and 20 per IP apply.
- **Mail budgets.** Reset and sign-up mails each count per IP (10, shared) and per (inbox, IP) (3) an hour:
  over those the caller gets `429`. Per inbox across IPs (10 an hour) a reset answers the same `202` and
  sends nothing, since the inbox already holds valid links; sign-up answers `429`. Known and unknown emails
  spend the same budgets and get the same answers.
- **Change and removal links** count per IP (the shared 10) and per account (10 an hour), never per inbox: the
  request carries a proof, so strangers registering the address cannot spend them. A reset clears the account's
  link budget: it proves the mailbox, and whoever spent it with the password no longer has one.
- **What a stranger can still do to sign-up.** With four IPs he can spend an inbox's 10 sign-up mails for an
  hour, so the owner's email sign-up (and `/me/email`, and the code to a new address) gets `429` until the hour ends. He cannot burn her
  code: it belongs to her own `pendingId`, which only her browser knows. She can still create the account
  with a passkey, which needs no mail, and add the email later. Acceptable for a demo; nothing is lost.
- **Sign count.** A count that does not increase is a clone signal and the sign-in is refused, a drop
  from nonzero back to 0 included. Only 0 then 0 passes (synced passkeys never count).
- **Common passwords** are compared after lowercasing and removing accents (`ñ` becomes `n`).

## Data shape (changes)

| pk | sk | adds |
|---|---|---|
| `ACCOUNT#<id>` | `META` | `epoch`, `recovery` (reset-link generation), `emailAt`, `emailKeeps` (ids of passkeys that still exist and were registered before the email); each credential gains `createdAt` |
| `RESET#<sha256(token)>` | `META` | `email`, `accountId`, `recovery`, `ttl` (1 hour); replaces `CODE#…/RESET` |
| `PENDING#…`, `CHALLENGE#…` | | `epoch` when made by a signed-in account; `replaces` on a change of email |
| `SESSION#<sha256>` | `META` | `epoch` |
| `EMAILCHG#<sha256(token)>` | `META` | `accountId`, `epoch`, `email` (current), `newEmail?` + `passwordHash?` (a change), `ttl` (1 hour) |
| `DEVICE#<sha256>` | `META` | `accountId`, `epoch`, `ttl` (180 days) |
| `RATE#…` | | `mail-reset`, `mail-signup` keyed by inbox and IP, `mail-reset-all`, `mail-signup-all`; `mail-link` per account; `proof` per session |

A missing `epoch` or `recovery` reads as `""`, so rows written before this change stay valid.

## Routes

| Route | Change |
|---|---|
| `POST /auth/email/login` | body may carry `device`; answer carries a new `device` |
| `POST /auth/email/verify`, `POST /auth/password/reset` | answer carries `device` |
| `POST /auth/password/forgot` | mails a link instead of a code |
| `POST /auth/password/reset` | `{token, password}`; removes the passkeys newer than the email, rotates the epoch and the recovery generation, ends every session, then clears the account's link budget; `400 LINK_INVALID` |
| `GET /me/devices` | `{devices: [{id, alg, createdAt}]}` |
| `POST /me/devices/verify`, `POST /me/email` | need `proof` (`403 PROOF_REQUIRED`, `403 PROOF_INVALID`) |
| `POST /me/devices/remove` | `{id, proof}`: `{session, account}`; `404` unknown id, `409 LAST_ACCESS` |
| `POST /me/email/remove`, `POST /me/email/change` | need `proof`; `202 {sent}`, a link to the current address |
| `POST /auth/email/confirm` | `{token}`: removal `200 {removed: true}`; change `202 {sent, pendingId, email}`; `400 LINK_INVALID` |
| `GET /me` | `account.emailAt` |

Cuenta lists each passkey with "Quitar" and the email with "Cambiar" and "Quitar". Each of these and "Agregar
este teléfono" first asks for the password, or the fingerprint when the account has a passkey. A change or removal
then says to confirm from the current mailbox. `#/restablecer/<token>` asks for the new password and
`#/correo/<token>` confirms the change or removal (each token leaves the address bar).

## Left as is

A stranger with many IPs can still spend the per-inbox caps for an hour: the reset ones cost the owner
nothing, the sign-up ones are above. A phone that never signed in has no device token, so 5 wrong passwords
from anyone still hold its correct password at `429` for 15 minutes; the owner can still recover by mail.
Someone with the password (or a passkey) and a session can add a passkey; a reset by mail removes it when it is
newer than the first email. Someone with one of the owner's passkeys has the account: a passkey is full proof. An account that started with its
email cannot drop it, even after adding a passkey: that passkey is newer than the email and would leave with it.
Someone with the password can fill the owner's inbox with confirmation links, within the mail budgets, and spend
the account's 10 links an hour: until she resets, her own change or removal gets `429` for the rest of that hour. Confirming a
removal rotates the epoch, so the phone that asked signs in again with its passkey.
