# Email accounts and hidden deals

Goal: a person whose phone or browser cannot use a passkey can still have an account, and anyone can
remove a deal from their screens without the deal ever leaving the database. Decided by the owner on
2026-12-03. It builds on `docs/design/accounts.md` (F-13), whose sessions, viewer rule and API stay as
they are.

## 1. Email and password (F-15)

### Rules

- **Passwords** are hashed with `hashlib.scrypt` (n=2^14, r=8, p=1, 16-byte random salt, 32-byte key),
  stored as `scrypt$n$r$p$salt$hash` (base64url). Never logged, never returned. Length 10 to 128,
  not equal to the email, not in a short embedded list of common passwords.
- **Codes** are 6 digits from `secrets.randbelow`, stored only as SHA-256, valid 10 minutes, one use,
  at most 5 wrong tries, then the code is dead and a new one must be requested.
- **Only a verified email owns an address.** Registering, or adding an email to a passkey account,
  creates a *pending* record with its own random `pendingId`, password hash and code. Nothing owns the
  address until someone proves they read that inbox: `verify` must name the `pendingId` the browser got
  back from `register`, so a code mailed for somebody else's pending record (an attacker who registered
  your email first) is useless to you and to them. Only then is `EMAIL#` written, with a condition
  that no verified owner exists yet. Pending records never block a new registration. (Review of PR #28
  found that the first version let an attacker pre-claim an email and keep a password on the victim's
  account.)
- **No account enumeration.** Register, resend and forgot-password always answer `202 {sent: true}`;
  register also returns a `pendingId`, and stores a real pending record even when the email already
  has a verified owner (its verify answers 409, and its resend sends the "you already have an
  account" note), so resend does the same work in every case. Each of these requests sends exactly one email: the code, or "you already have an
  account" on register for a verified email, or "there is no account with this email" on forgot for an
  unknown one, so the work done does not depend on whether the email exists. A wrong email, a wrong
  password and an unverified registration give the same `401` and take the same time: an unknown email
  still runs scrypt against a fixed dummy hash.
- **Rate limits** in the same table (`RATE#…` rows with `ttl`): 5 failed logins per email per 15
  minutes, 20 per IP (`requestContext.http.sourceIp`) per 15 minutes. Mail has three budgets so a
  stranger cannot lock the owner out: 3 sign-up mails (register, resend, `/me/email`) and 3 reset
  mails (forgot) per address per hour, counted on the address without its `+` tag, and 10 mails of
  any kind per IP per hour. Over a limit: `429` with a plain message.
- **Pending records** live at most 24 h; no code issued for one is valid past that, even after a resend.
- **Password reset** revokes every session of the account, then signs in on the device that reset it.
  A session with no `ACCOUNT#<id>`/`SESSION#` index row is refused, so no session escapes a reset.
- Emails are trimmed and lowercased before any lookup. `+` tags are kept.

### Data shape (new key families)

| pk | sk | holds |
|---|---|---|
| `EMAIL#<email>` | `META` | `accountId`, `passwordHash`, `verifiedAt`, written only by a successful verify (condition: not exists, so one owner per email) |
| `PENDING#<sha256(email)>` | `<pendingId>` | `passwordHash`, `displayName` or `accountId` (adding to a passkey account), `codeHash`, `tries`, `ttl` (24 h; the code inside expires in 10 min) |
| `CODE#<sha256(email)>` | `RESET` | `codeHash`, `tries`, `ttl`; only for an email with a verified owner |
| `RATE#<kind>#<key>` | `<window start>` | `count`, `ttl` |
| `ACCOUNT#<accountId>` | `SESSION#<sha256>` | `ttl`; lets a reset revoke all sessions |

`ACCOUNT#<id>`/`META` gains `email` (shown masked in Cuenta: `ma***@gmail.com`). An account can have a
password, passkeys, or both.

### API

| Route | Body | Returns |
|---|---|---|
| `POST /auth/email/register` | `{email, password, displayName}` | `202 {sent, pendingId}`; a pending record and its code |
| `POST /auth/email/verify` | `{email, pendingId, code}` | `{session, account}`; creates the account, or links the email to the passkey account that asked |
| `POST /auth/email/resend` | `{email, pendingId}` | `202 {sent}`; a new code for that pending record, nothing for an unknown one |
| `POST /auth/email/login` | `{email, password}` | `{session, account}`, `401`, `429` |
| `POST /auth/password/forgot` | `{email}` | `202 {sent}`; a RESET code if the email exists |
| `POST /auth/password/reset` | `{email, code, password}` | `{session, account}` |
| `POST /me/email` | `{email, password}` (signed in) | `202 {sent, pendingId}`; a pending record bound to this account; linked only by `/auth/email/verify` |

### Sending email

A `Mailer` adapter next to `backend/trato/adapters/fakes.py`:

- `FakeMailer` keeps the messages in memory. Tests read codes from it.
- The dev server prints each code to its console and lists the last ones at `GET /dev/mail`.
- `SesMailer` sends through Amazon SES with the runtime's boto3 (no bundling). The stack gives the
  api Lambda `ses:SendEmail` on one identity and the `MAIL_FROM` environment variable.

Sending real email needs a verified SES sender, and outside the SES sandbox it needs AWS approval.
Both are human steps before deploy. No test sends email.

### Screens

- **Bienvenida**: "Crear cuenta" and "Ya tengo cuenta". Each opens its own screen; neither calls the
  passkey API directly. "Seguir sin cuenta" stays.
- **Entrar**: email and password, "¿Olvidaste tu contraseña?", and below them "Entrar con huella o
  cara" when the browser supports passkeys.
- **Crear cuenta**: name, email and password, or "Crear con huella o cara". Then **Revisa tu correo**:
  six boxes for the code, "Reenviar" after 60 seconds, and a plain explanation of where the code went.
- **Cuenta**: "Correo y contraseña" (add, or show the masked email) next to "Accesos con huella".
- A passkey error names what happened. Cancelled, no passkey for this site on this device, the
  browser cannot, and "open the app at localhost, not 127.0.0.1" are different messages, and an
  unknown error shows its `name` in small type so a bug report carries it.

## 2. Hidden deals (F-16)

Hiding removes a deal from one person's lists. It never deletes, cancels or changes the deal, and the
other party still sees it.

- Stored per person: `ACCOUNT#<id>`/`DEAL#<dealId>` gains `hiddenAt` and `hiddenAtVersion` (the deal's
  `version` when hidden). Without an account, the browser keeps the same two fields per deal in
  `localStorage`.
- **When allowed:** while no money can be in custody. Allowed in Draft, Proposed, PartiallySigned,
  Closed and Expired. Refused in AwaitingFunds, FundedInPerson and Settling (`409 MONEY_HELD`, "No
  puedes ocultar un trato mientras hay dinero en juego").
- **It comes back by itself** when the deal changes after it was hidden (`version` greater than
  `hiddenAtVersion`). A buyer paying a deal the seller hid shows it again.
- `POST /me/deals/<id>/hide`, `POST /me/deals/<id>/unhide`; `GET /me/deals` leaves hidden deals out,
  `GET /me/deals?hidden=1` lists only them. The deal itself, its ledger and its audit stay untouched.
- Screens: "Ocultar" on each card in Inicio and Historial, with a confirmation that says the deal
  stays saved for any clarification; an undo toast; "Ver tratos ocultos" at the end of Historial with
  "Mostrar de nuevo".

## Order of work

F-15 and F-16 run in parallel. Both edit `web/app.js` and the accounts routes, so whichever merges
second rebases on the first. F-15 is security code: worker, verifier, then the independent reviewer.
