# Accounts, passkeys and the full app

Goal: turn the deal flow into a complete phone app. A person signs in with a passkey (fingerprint or
Face ID), lands on a home screen, sees the history of their deals and payments on any phone, and
manages their account. A deal still works with no account: the invite link stays the way a buyer from
Marketplace or WhatsApp joins in under two minutes.

Decided by the owner on 2026-12-03: passkeys, no passwords, no SMS.

## Constraints that shape it

- No new AWS service and no Docker bundling (`infra/stack.py` header). Passkey verification is pure
  standard-library Python: ES256 (ECDSA P-256) and RS256 (Windows Hello), plus a minimal CBOR reader.
  Tests sign with `cryptography`, which is already in the venv through moto.
- The table stores no secret in clear: session tokens and capability tokens are stored as SHA-256.
- WebAuthn rejects IP addresses as the relying party. The dev server is opened at
  `http://localhost:8787`, never `127.0.0.1`. A phone on the LAN (plain http) cannot use passkeys;
  it can still use invite links.
- Every new route is a `/auth/*` or `/me*` route on the existing `api` Lambda.

## Data shape (one table, new key families)

| pk | sk | holds | written by |
|---|---|---|---|
| `ACCOUNT#<accountId>` | `META` | `displayName`, `createdAt`, `credentials: [{id, alg, publicKey, signCount}]` | register, add device, rename |
| `ACCOUNT#<accountId>` | `DEAL#<dealId>` | `role` (SELLER or BUYER), `title`, `amount`, `linkedAt` | create, join or claim while signed in |
| `CRED#<credentialId>` | `META` | `accountId` | register, add device (condition: not exists) |
| `CHALLENGE#<id>` | `META` | `kind` (register or login), `challenge`, `accountId?`, `ttl` (+5 min) | options; deleted on verify with a condition, so each challenge works once |
| `SESSION#<sha256>` | `META` | `accountId`, `ttl` (+30 days) | verify; deleted on logout |
| `DEAL#<id>` | `META` | new map `accounts: {accountId: party}` next to the token hashes | link |

`accountId` and `challenge` come from `secrets.token_urlsafe(16)` and `secrets.token_bytes(32)`.

## Who is the viewer

One function decides it, `viewer(deal_parties, deal_accounts, headers) -> Party | None`:
the capability token (`Authorization: Bearer`) wins, else the session (`X-Trato-Session`) whose account
appears in the deal's `accounts`. Every deal route calls only this. `view(deal, viewer)` is unchanged,
so the CoDi charge is still shown only to the buyer.

## API

| Route | Body | Returns |
|---|---|---|
| `POST /auth/register/options` | `{displayName}` | `{challengeId, publicKey}` (creation options, `residentKey: required`, `userVerification: required`, algs -7 and -257) |
| `POST /auth/register/verify` | `{challengeId, credential}` | `{session, account}` |
| `POST /auth/login/options` | `{}` | `{challengeId, publicKey}` (no `allowCredentials`: discoverable) |
| `POST /auth/login/verify` | `{challengeId, credential}` | `{session, account}`; rejects a sign count that goes backwards, except 0 |
| `POST /auth/logout` | `{}` | `{}` |
| `GET /me` | | `{account, stats: {active, closed, protectedAmount}, profile}` |
| `POST /me` | `{displayName}` | `{account}` |
| `GET /me/deals` | | `{deals: [{dealId, role, title, amount, state, status, linkedAt, movements: [{reason, amount}]}]}`, newest first; `movements` comes from the deal's ledger transactions (`store.ledger`) |
| `POST /me/deals/claim` | `{dealId, token}` | `{deal}`; links a deal this browser already holds a token for |
| `PATCH /me/profile` | `{legalName, phone?}` | `{profile}`; the phone is never verified |
| `PUT /me/payout`, `DELETE /me/payout` | `{clabe, proof}`, `{proof}` | `{profile}`; the same proof as an access change, and a mail with the last 4 digits |
| `POST /me/privacy` | `{version}` | `{profile}`; only `PRIVACY_VERSION` (`trato/config.py`, also `privacyVersion` in `config.json`) |
| `POST /me/devices/options`, `POST /me/devices/verify` | as register | adds a passkey to the signed-in account |

`profile` is `{legalName, phone: {number, verified: false} | null, clabe: {bank, last4} | null, privacy:
{version, at} | null}`. The whole CLABE (`ACCOUNT#<id>` `payoutClabe`) never leaves the backend through the API, a
mail or a log: only `python -m trato.ops` prints it, for a seller whose release waits for the SPEI. The CDK context
`contactEmail` (optional, public) reaches `config.json` for the privacy notice.

`POST /deals` and `POST /deals/<id>/join` link the deal to the account when a session is present.
A party already linked to another account cannot be claimed again (409 `ALREADY_LINKED`).

The relying party ID and the expected origin come from the `WEB_ORIGIN` environment variable:
`https://<cloudfront domain>` in the stack and `http://localhost:8787` in the dev server.

## Screens (web/)

A bottom tab bar on every screen except the deal flow: Inicio, Historial, Cuenta, and a centered
"Crear trato" button.

- **Bienvenida** (no session): what TratoSeguro does in one line, "Crear cuenta con tu huella",
  "Ya tengo cuenta", and "Seguir sin cuenta". An invite link skips it and goes straight to the deal.
- **Inicio**: greeting, the deals waiting on you first ("Te toca pagar", "Te toca entregar"), then the
  active ones, and the total protected right now.
- **Historial**: every deal and its money movements (paid, held, released, returned) from the ledger,
  filters Activos and Cerrados, and a search by title.
- **Cuenta**: name, passkeys on this account and "Agregar este teléfono", a simple reputation (deals
  closed without a dispute), the simulated-custody notice, help, and "Cerrar sesión".
- After signing in, deals this browser already holds tokens for are claimed once, so nothing is lost.

All of it follows `design/README.md`; `tools/design_system.py` judges colors, fonts and shadows.

## Order of work

1. **F-13 accounts backend** (one owner, independent review): the passkey verifier, the store, the
   routes, `WEB_ORIGIN` in the stack and the dev server. The API above is the contract F-14 builds on.
2. **F-14 full app** (bakeoff of three): the screens above on top of F-13's API.

## Out of scope for the hackathon

Account recovery without a device, KYC, CLABE capture (payouts are simulated), WhatsApp
notifications, and the mediator and risk consoles.
