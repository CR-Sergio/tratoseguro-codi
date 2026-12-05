# Cuenta and help

The Cuenta tab shows reputation, access methods and a Ayuda section of question and answer items, in the phone's dark or light scheme.

## Sub-features

- `cta-help` each Ayuda question opens to its answer.
- `cta-scheme` dark and light render with different backgrounds.
- `cta-reputation` `#reputacion` counts released deals.

## How to get to it (user POV)

- Cuenta tab (`#/cuenta`) while signed in. Dark mode is the phone's setting.

## Driving it with drive.py

Preconditions: fresh server.

- **Help in both schemes.** `drive.py theme --out <dir>`. For each scheme a context with `color_scheme` set signs up by email, opens `#/cuenta`, taps "¿Y si cambio de teléfono?", sees "Entra con “Ya tengo cuenta”", and records the body background; the two must differ.
- **Reputation.** The last step of `drive.py pay-release --out <dir>`.
- **Proof.** `theme/01-ayuda-dark.png`, `theme/02-ayuda-light.png`.

## Gotchas

- The scheme check compares computed `body` background only; read the two screenshots for contrast and legibility.
- Cuenta for a signed-out person shows a gate ("Entrar o crear cuenta"), not the page.
