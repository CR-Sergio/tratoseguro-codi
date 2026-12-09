# Disputes and Mediación

The seller of an in-person deal can stop the meetup refund by reporting a problem. The buyer answers, and a team member on the mediator list rules from Mediación with the passkey pinned to their account.

## Sub-features

- `dispute-report` "Reportar un problema" on the seller's scan screen, then "Pedir revisión"; both parties see "Algo no cuadra. Lo revisamos juntos.".
- `dispute-mediacion` Cuenta shows "Abrir Mediación" only for a mediator; `#/mediacion` groups cases under "Esperando respuesta", "Lista para decidir" and "Resueltas".
- `dispute-ruling` `#/mediacion/<dealId>` has "Liberar a quien vende" and "Devolver a quien compra", a required note ("Ambas partes leerán este motivo") and "Confirmar con mi huella". Only a passkey proves it.
- `dispute-outcome` both parties read the ruling and its note, the receipt has the "Disputa" section, and the seller's "tratos cerrados sin disputa" stays at 0.

## How to get to it (user POV)

- Seller: the deal screen (`#/trato/<id>`) of a paid in-person deal. Mediator: Cuenta, then "Abrir Mediación" (`#/mediacion`).

## Driving it with drive.py

Preconditions: fresh server. The journey signs up a mediator with a virtual passkey and pins it with `POST /dev/mediator` before anyone opens a deal, because the app reads `config.json` once per page load.

- **Dispute.** `drive.py dispute --out <dir>`. Also `backend/tests/ui_checks/ui_dispute.py`, which adds the refusal while the buyer has not answered.
- **Proof.** `dispute/03-mediacion-esperando.png`, `dispute/04-caso-listo.png`, `dispute/05-caso-resuelto.png`, `dispute/08-cuenta-cero.png`.

## Gotchas

- A mediator who is a party of the deal gets `OWN_DEAL`; use a third account.
- Refusals for a mediator other than the pinned device: `PASSKEY_REQUIRED`. Refusals that depend on the clock (`DISPUTE_OVER`, `RATE_LIMITED`) are not driven here.
