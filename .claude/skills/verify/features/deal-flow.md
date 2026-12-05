# Deal flow

A seller creates a deal and sends an invite; a buyer with no account opens it, both sign, the buyer pays a CoDi QR, shows a one-use pass after checking the item, the seller enters it, and the money is released.

## Sub-features

- `deal-create` creates a deal from title and price and shows the invite link.
- `deal-invite` lets a buyer open the link with no account and see the contract.
- `deal-sign` needs the read box ticked; the first signer waits, the second moves the deal on.
- `deal-pay` shows the CoDi QR and amount; "Simular pago" (dev server) pays it.
- `deal-handover` refuses the pass until three checks are ticked, then shows a code.
- `deal-release` takes the code from the seller, pays out, settles both screens.
- `deal-photos` seals up to 6 photos; both sides see "Fotos selladas: N".

## How to get to it (user POV)

- Crear trato tab (`#/nuevo`), or "Crear trato" on Inicio.
- The invite link `#deal=<id>&invite=<token>` sent to the buyer; it works once.

## Driving it with drive.py

Preconditions: fresh server.

- **Full lifecycle.** `drive.py pay-release --out <dir>`. Seller signs up by email, creates "Bici de montaña" for 1500 and signs. Buyer (second context) opens the invite and signs, sees "Paga con CoDi", the QR (aria-label "Código QR de cobro CoDi") and $1,500; seller sees "Los dos firmaron". Buyer presses "Simular pago": buyer sees "Tu dinero está guardado", seller sees "El dinero ya está guardado.". Buyer presses "Ya lo tengo, mostrar QR" (toast refuses), ticks `#c0 #c1 #c2`, presses again, reads the code in `details p.mono`. Seller types it in `#pase`, "Confirmar con el código": seller heading "Recibes $1,500", buyer heading "Quien vende recibió $1,500". Second view: seller Historial, filter "Cerrados", card says "Recibiste tu dinero." with movement "Liberado a quien vende"; Cuenta `#reputacion` is 1.
- **Photos.** `drive.py photos --out <dir>`. Guest seller attaches two generated JPEGs to `#fotos`, creates; `#sellos` reads "Fotos selladas: 2" for seller and buyer, and the buyer has two "Ver foto N de 2" buttons.
- **Create and invite only.** The first half of `drive.py passkey --out <dir>`.
- **Proof.** `pay-release/02-comprador-paga.png`, `06-comprador-pase.png`, `07-vendedor-trato-hecho.png`, `photos/03-comprador-fotos.png`.

## Gotchas

- Money shows as `$1,500`, not `$1,500.00`. Match the amount with a regex.
- The second signer never sees "Ya firmaste"; the screen jumps to payment.
- Screens update on a 3 s poll. Wait with `expect`, not sleeps.
- "Simular pago" exists only when `/config.json` has `dev: true`. A deployed build has no such button; real payment is out of scope.
- The handover camera scan is not driven; the journey types the code, which the app offers as the fallback.
- Photos are re-encoded in the browser; the driver draws its own JPEGs on a canvas, so no image files are needed.
