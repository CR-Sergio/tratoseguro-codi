# Cancelling a deal

Either party can cancel while no CoDi charge exists (Proposed, PartiallySigned). The invitation stops working and no money moves.

## Sub-features

- `cancel-seller` "Cancelar trato" asks once; "Sí, cancelar" shows "Trato cancelado" and "Cancelaste este trato.".
- `cancel-invite` the buyer's invite then shows "Este trato se canceló" with no "Firmar trato".
- `cancel-buyer` a buyer who signed can cancel too; the seller sees "Quien compra canceló este trato.".
- `cancel-closed` once both signed there is no "Cancelar trato" (the CoDi charge may exist); covered by `backend/tests/ui_checks/ui_cancel.py`, not by drive.py.

## How to get to it (user POV)

- The deal screen (`#/trato/<id>`), button "Cancelar trato" under the signing box.

## Driving it with drive.py

Preconditions: fresh server; the journey makes a guest seller and two buyer phones.

- **Cancel.** `drive.py cancel --out <dir>`. Seller creates "Bici de montaña", cancels, a second phone opens the invite. Then "Guitarra eléctrica": buyer signs, cancels; the seller's screen updates on the 3 s poll.
- **Proof.** `cancel/02-confirma-cancelar.png`, `cancel/03-vendedor-cancelado.png`, `cancel/04-invitacion-cancelada.png`, `cancel/07-vendedor-ve-cancelacion.png`.

## Gotchas

- Screenshot numbers shift if a step adds one; read `result.json` for the step list.
- Cancelling is final: there is no undo.
