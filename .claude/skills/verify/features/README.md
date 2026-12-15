# TratoSeguro CoDi verification map

Index of what a user can do and the `drive.py` journey that proves it. Read the feature file, run its journey, cite its screenshots.

## Baseline

- Every journey starts from an empty server (fresh moto table, no accounts, no deals) and creates its own users, so journeys never depend on each other and `all` is safe.
- Emails are `@ejemplo.test`; the six-digit code, and the one-use token of a link mail (reset, change of email), are read from `GET /dev/mail`, the dev stand-in for the inbox.
- Passkeys need the virtual authenticator and `http://localhost`. Never drive `127.0.0.1`.
- Report a feature that no journey covers as unverified. Do not claim a nearby journey covers it.

## Features

| Feature | Journey | File |
|---|---|---|
| Passkey sign-up, sign-in on a new phone | `passkey` | [accounts.md](./accounts.md) |
| Email sign-up with mailed code, wrong and right password | `email` | [accounts.md](./accounts.md) |
| Forgot password: mailed link, new password, link used once | `recovery` | [accounts.md](./accounts.md) |
| Proof (password) to add and remove a passkey in Cuenta | `proof` | [cuenta.md](./cuenta.md) |
| Change email through the current mailbox, code to the new one | `email-change` | [cuenta.md](./cuenta.md) |
| Create deal, invite, buyer joins without an account | `passkey`, `pay-release` | [deal-flow.md](./deal-flow.md) |
| Sign, pay with CoDi, handover pass, release | `pay-release` | [deal-flow.md](./deal-flow.md) |
| Deal photos sealed into the contract | `photos` | [deal-flow.md](./deal-flow.md) |
| Historial list and hide / show again | `passkey`, `hide` | [historial.md](./historial.md) |
| Cuenta: help answers, dark and light | `theme` | [cuenta.md](./cuenta.md) |
| Cancel a deal before any CoDi charge; seller and buyer | `cancel` | [cancel.md](./cancel.md) |
| Closing receipt, who can open it, print layout | `receipt` | [receipt.md](./receipt.md) |
| Dispute: seller reports, buyer answers, mediator rules with a passkey, receipt | `dispute` | [dispute.md](./dispute.md) |
| Bienvenida, first-run tour, its pop-up and "No volver a repetir", Cuenta "Ver el recorrido otra vez" | `welcome` | [welcome.md](./welcome.md) |

Not covered yet: refund and expiry (timers), removing the email (`Quitar correo`) and the `#/correo/<token>` removal page, proof with a passkey instead of the password, filters and search in Historial, the camera scan of the handover QR (`BarcodeDetector`), the offline service worker.
