# Closing receipt

A finished deal has a receipt (contract fingerprint, signatures, payment, how it ended) that only its two parties can open, and that prints cleanly.

## Sub-features

- `receipt-open` "Ver comprobante" on the closed deal opens `#/trato/<id>/comprobante` with the full 64-character fingerprint.
- `receipt-same-hash` the fingerprint equals the one both parties saw when signing.
- `receipt-refused` the same route without a party token shows "Este trato no es tuyo." and no receipt.
- `receipt-print` in print media the tab bar, the header and "Guardar o imprimir" are hidden.
- `receipt-refund` receipt after a refund; covered by `backend/tests/ui_checks/ui_receipt.py` (needs the lapse server), not by drive.py.

## How to get to it (user POV)

- A closed deal screen, link "Ver comprobante".

## Driving it with drive.py

Preconditions: fresh server; the journey runs a whole deal to release as guests.

- **Receipt.** `drive.py receipt --out <dir>`. Guest seller and buyer sign, pay with "Simular pago", pass the code. Both open the receipt and compare the `#huella` text with the contract's. A third context opens the receipt URL and is refused. The seller then loads Historial (tabs visible, hidden under `emulate_media(print)`) and the receipt (print hides `header.barra` and the print button).
- **Proof.** `receipt/01-comprobante-vendedor.png`, `receipt/02-comprobante-comprador.png`, `receipt/03-comprobante-extrano.png`, `receipt/05-impresion-comprobante.png`.

## Gotchas

- The deal route has no tab bar even on screen, so the print check on tabs runs on Historial.
- The refused route needs a context with no stored session; the journey opens a fresh phone.
