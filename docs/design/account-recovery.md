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

## Rules

- **Fresh proof.** A session remembers when it was issued (`issuedAt`). Adding a passkey
  (`/me/devices/options`), removing one, and adding an email (`/me/email`) need a session younger than
  5 minutes, else `403 REAUTH_REQUIRED`. The app then asks the person to sign in again (password, or
  an existing passkey for a passkey-only account) and repeats the step.
- **Account epoch.** `ACCOUNT#<id>/META` holds a random `epoch`; every session row stores the epoch
  the sign-in read *before* checking the password or passkey. A session whose epoch differs from the
  account's is refused, so a sign-in that started before a reset dies even if it is written after.
  A password sign-in also writes its session with a condition that `passwordHash` is still the hash
  it checked.
- **Reset is recovery.** It proves the mailbox, so in one transaction it sets the new password, a new
  epoch, and removes every passkey (`credentials` and their `CRED#` rows). Every session ends; the
  resetting device signs in and may add its passkey again at once (its session is fresh).
- **List and remove.** `GET /me/devices` lists passkeys; `POST /me/devices/remove {id}` (fresh proof)
  removes one, rotates the epoch (every other device is signed out) and returns a new session for
  this device. The last way in (the only passkey of an account without email) cannot be removed (`409`).
- **Login limits per device.** A successful password sign-in returns a `device` token (stored as
  SHA-256 in `DEVICE#`, bound to the account and its epoch). A login that sends a valid one for that
  account is counted on that device (5 failures / 15 min), not on the email, so strangers' failures
  never lock out the owner's known phone. Without one, the existing 5 per email and 20 per IP apply.
- **Reset codes per IP.** Wrong codes count per (email, IP) (5 / 15 min), per code (10 total) and per
  email (20 / hour). Reset mails and sign-up mails each count per IP (10, shared), per (inbox, IP) (3)
  and per inbox (10) an hour, in separate budgets.
  A stranger now needs several IPs and dozens of requests to deny an hour, and brute force stays near
  today's rate (about 20 guesses an hour on one account).
- **Sign count.** A count that does not increase is a clone signal and the sign-in is refused, a drop
  from nonzero back to 0 included. Only 0 then 0 passes (synced passkeys never count).
- **Common passwords** are compared after lowercasing and removing accents (`ñ` becomes `n`).

## Data shape (changes)

| pk | sk | adds |
|---|---|---|
| `ACCOUNT#<id>` | `META` | `epoch`; each credential gains `createdAt` |
| `SESSION#<sha256>` | `META` | `issuedAt`, `epoch` |
| `DEVICE#<sha256>` | `META` | `accountId`, `epoch`, `ttl` (180 days) |
| `RATE#…` | | `mail-reset`, `mail-signup` keyed by inbox and IP, `mail-reset-all`, `mail-signup-all`, `reset-try`, `reset-try-all` |

A missing `epoch` reads as `""`, so rows written before this change stay valid.

## Routes

| Route | Change |
|---|---|
| `POST /auth/email/login` | body may carry `device`; answer carries a new `device` |
| `POST /auth/email/verify`, `POST /auth/password/reset` | answer carries `device` |
| `POST /auth/password/reset` | removes every passkey, rotates the epoch, ends every session |
| `GET /me/devices` | `{devices: [{id, alg, createdAt}]}` |
| `POST /me/devices/options`, `POST /me/email` | `403 REAUTH_REQUIRED` with a session older than 5 min |
| `POST /me/devices/remove` | `{id}`, fresh: `{session, account}`; `404` unknown id, `409 LAST_ACCESS` |

Cuenta lists each passkey with "Quitar", and on `REAUTH_REQUIRED` sends the person to sign in again.

## Left as is

A stranger with many IPs can still spend the per-inbox caps for an hour; the owner's known phone still
signs in. A phone that never signed in has no device token, so 5 wrong passwords from anyone still hold
its correct password at `429` for 15 minutes (the per-email limit stays as the brute-force stop); the
owner can still recover by mail, and once signed in that phone is counted on its own token.
