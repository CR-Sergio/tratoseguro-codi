# Bienvenida and the first-run tour

Journey: `welcome`. Run `python3 .claude/skills/verify/drive.py welcome --out <dir>`.

Preconditions: fresh server (the driver starts it). The journey signs up one email account per colour scheme.

- **Bienvenida.** A signed-out person at `/` sees heading "Tu dinero, bien cuidado", the buttons "Crear cuenta" and "Iniciar sesión", "Cómo funciona" with three steps, and "Seguir sin cuenta". An invitation link (`#deal=...&invite=...`) skips it.
- **Tour.** Right after the email code is confirmed the account lands on the tour: "Saltar" at the top left, "N de 4", dots, "Siguiente"; the last step says "Listo".
- **Pop-up.** "Saltar" and "Listo" open a dialog "Listo, ya sabes cómo va" with "No volver a repetir", "Ahora no" and an X ("Cerrar"). Escape closes it. "Ahora no" and the X leave without saving: the tour shows again at the next sign-in.
- **Kept by the account.** "No volver a repetir" calls `POST /me/tour`; `GET /me` then says `account.tourDone: true`, on any phone.
- **Cuenta.** Ayuda has "Ver el recorrido otra vez".
- **Proof.** Screenshots `welcome/01-bienvenida-light.png`, `welcome/02-recorrido-light.png`, `welcome/03-popup-light.png` and the `-dark` ones.

## Gotchas

- Every journey that signs up now starts in the tour; the helpers call `leave_tour(page)` (Saltar, then "No volver a repetir") before looking for "Hola, <name>".
