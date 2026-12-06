# Cuenta and help

The Cuenta tab shows reputation, the linked email, passkeys and a Ayuda section of question and answer items, in the phone's dark or light scheme.

## Sub-features

- `cta-help` each Ayuda question opens to its answer.
- `cta-scheme` dark and light render with different backgrounds.
- `cta-reputation` `#reputacion` counts released deals.
- `cta-proof` adding or removing a passkey asks for the current password (or the fingerprint) in the same step; wrong is refused in Spanish.
- `cta-email-change` "Cambiar correo" mails a link to the current address; its page asks for the code sent to the new one; Cuenta then shows the new address.

## How to get to it (user POV)

- Cuenta tab (`#/cuenta`) while signed in. Dark mode is the phone's setting.

## Driving it with drive.py

Preconditions: fresh server.

- **Help in both schemes.** `drive.py theme --out <dir>`. For each scheme a context with `color_scheme` set signs up by email, opens `#/cuenta`, taps "¿Y si cambio de teléfono?", sees "Entra con “Ya tengo cuenta”", and records the body background; the two must differ.
- **Reputation.** The last step of `drive.py pay-release --out <dir>`.
- **Proof of access.** `drive.py proof --out <dir>`. Email sign-up on a phone with a virtual authenticator; Cuenta, "Agregar este teléfono" shows "Tu contraseña de ahora"; a wrong password shows "No pudimos confirmar que eres tú" in `p.error[role=alert]` and keeps the field; the right one lists "Acceso 1"; "Quitar" asks the password again and removes it; "Agregar este teléfono" asks again.
- **Email change.** `drive.py email-change --out <dir>`. Cuenta, "Cambiar correo", `#correo` (new), `#clave` (password for the new address), "Cambiar correo", password proof, "Revisa tu correo de ahora"; link from `/dev/mail` (subject "Confirma el cambio de correo") opened at `#/correo/<token>`, "Confirmar cambio", six-digit code of the new address, "Confirmar correo", Cuenta shows it.
- **Proof.** `proof/02-clave-mala.png`, `proof/03-huella-agregada.png`, `email-change/01-confirma-desde-correo-actual.png`, `email-change/03-cuenta-correo-nuevo.png`, `theme/01-ayuda-dark.png`, `theme/02-ayuda-light.png`.

## Gotchas

- The scheme check compares computed `body` background only; read the two screenshots for contrast and legibility.
- Cuenta shows the email masked (`ol***@ejemplo.test`), and so does the mailbox note; two addresses with the same first two letters look equal. Removing the email (`Quitar correo`) is not driven yet.
- Cuenta for a signed-out person shows a gate ("Entrar o crear cuenta"), not the page.
