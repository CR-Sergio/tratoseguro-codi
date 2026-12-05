# Accounts

A person signs up with a fingerprint or face (passkey) or with email and password confirmed by a mailed code, and signs back in on another phone.

## Sub-features

- `acc-passkey-signup` creates an account from a name and a passkey.
- `acc-passkey-login` enters on a phone with no local data through "Ya tengo cuenta".
- `acc-email-signup` creates an account, mails a 6-digit code, enters when the code is typed.
- `acc-email-login` refuses a wrong password with a message and accepts the right one.
- `acc-signout` returns to Bienvenida.

## How to get to it (user POV)

- Open the app with no account: Bienvenida offers "Crear cuenta", "Ya tengo cuenta", "Seguir sin cuenta".
- Cuenta tab, "Cerrar sesión".

## Driving it with drive.py

Preconditions: fresh server (the driver starts it).

- **Passkey.** `drive.py passkey --out <dir>`. Steps: Crear cuenta, name, "Crear con huella o cara", heading "Hola, <name>"; sign out; `localStorage.clear()` (a new phone); "Ya tengo cuenta", "Entrar con huella o cara", same heading.
- **Email.** `drive.py email --out <dir>`. Steps: Crear cuenta with name, `#correo`, `#clave`, heading "Revisa tu correo"; code from `/dev/mail` typed into the six `input[inputmode=numeric]`; "Confirmar correo"; sign out; wrong password shows text in `p.error[role=alert]` and stays on "Entrar"; right password shows "Hola, <name>".
- **Proof.** Screenshots `passkey/01-inicio-vacio.png`, `passkey/03-tras-cerrar-sesion.png`, `email/01-revisa-correo.png`, `email/03-clave-mala.png`.

## Gotchas

- Passkeys fail on `127.0.0.1` with a message about IP addresses. The driver uses `localhost`.
- A passkey lives in the virtual authenticator of one browser context. A second `phone()` has none.
- Signing out goes straight to Bienvenida; the sign-in step needs `localStorage.clear()` to be a real new phone.
- The mail box keeps the last 10 mails; the driver picks the latest to the address it typed.
