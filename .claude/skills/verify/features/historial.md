# Historial and hiding deals

A signed-in person sees their deals with where the money is, and can hide a deal that holds no money from their lists and bring it back later.

## Sub-features

- `hist-list` lists the person's deals in Historial with money status and movements.
- `hist-hide` asks for confirmation, then removes the deal from Historial and Inicio.
- `hist-unhide` "Ver tratos ocultos" lists it; "Mostrar de nuevo" restores it.
- `hist-new-phone` a new phone signed in with the passkey sees the same deals.

## How to get to it (user POV)

- Historial tab (`#/historial`). "Ocultar" under each deal that holds no money.

## Driving it with drive.py

Preconditions: fresh server; the journey signs up and creates a deal itself.

- **Hide.** `drive.py hide --out <dir>`. Passkey sign-up, create "Bici de montaña"; Historial, "Ocultar" shows "El trato se queda guardado..."; "Sí, ocultar" empties the list; Inicio no longer shows it; "Ver tratos ocultos" lists it; "Mostrar de nuevo" puts the article back.
- **List.** `drive.py passkey --out <dir>` step "Historial shows the deal", after signing in on a new phone.
- **Proof.** `hide/01-confirma-ocultar.png`, `hide/02-historial-sin-trato.png`, `hide/03-tratos-ocultos.png`, `passkey/04-historial.png`.

## Gotchas

- Deals in AwaitingFunds, FundedInPerson or Settling have no "Ocultar" button: money is held.
- A guest (no account) hides deals only in that browser; the journey covers the account path.
- After "Sí, ocultar" a toast with "Deshacer" shows for 8 s; the journey does not use it.
