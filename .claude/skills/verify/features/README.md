# TratoSeguro CoDi verification map

Index of what a user can do and the `drive.py` journey that proves it. Read the feature file, run its journey, cite its screenshots.

## Baseline

- Every journey starts from an empty server (fresh moto table, no accounts, no deals) and creates its own users, so journeys never depend on each other and `all` is safe.
- Emails are `@ejemplo.test`; the six-digit code is read from `GET /dev/mail`, the dev stand-in for the inbox.
- Passkeys need the virtual authenticator and `http://localhost`. Never drive `127.0.0.1`.
- Report a feature that no journey covers as unverified. Do not claim a nearby journey covers it.

## Features

| Feature | Journey | File |
|---|---|---|
| Passkey sign-up, sign-in on a new phone | `passkey` | [accounts.md](./accounts.md) |
| Email sign-up with mailed code, wrong and right password | `email` | [accounts.md](./accounts.md) |
| Create deal, invite, buyer joins without an account | `passkey`, `pay-release` | [deal-flow.md](./deal-flow.md) |
| Sign, pay with CoDi, handover pass, release | `pay-release` | [deal-flow.md](./deal-flow.md) |
| Deal photos sealed into the contract | `photos` | [deal-flow.md](./deal-flow.md) |
| Historial list and hide / show again | `passkey`, `hide` | [historial.md](./historial.md) |
| Cuenta: help answers, dark and light | `theme` | [cuenta.md](./cuenta.md) |

Not covered yet: refund and expiry (timers), "Agregar este teléfono", password reset, filters and search in Historial, the camera scan of the handover QR (`BarcodeDetector`), the offline service worker.
