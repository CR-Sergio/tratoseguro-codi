---
name: verify
description: Drive the TratoSeguro CoDi phone app (the web/ PWA on the real API handler, moto and FakePey) the way a person does and prove a feature works, with screenshots. Use to verify any change to web/, backend/trato/handlers or the deal flow, instead of writing throwaway Playwright scripts or skipping the browser.
---

# Verify TratoSeguro CoDi

Surface: a mobile web app (390x844), Spanish UI. One script, `drive.py`, starts its own server, drives Chromium through a named journey, saves evidence, stops the server. Run it from the repo root.

## Run

```
python3 .claude/skills/verify/drive.py doctor
python3 .claude/skills/verify/drive.py <journey>|all --out <evidence-dir>
python3 .claude/skills/verify/drive.py list
```

Journeys: `passkey`, `email`, `recovery`, `proof`, `email-change`, `hide`, `photos`, `theme`, `pay-release`, `cancel`, `receipt`. Pick them from `features/README.md`. Exit 0 means every requested journey passed; any failed step or JS page error exits 1; missing tooling exits 2 with the fix printed.

## Launch

`drive.py` runs `backend/tests/dev_server.py` (the same server as `pnpm dev`) with `.venv/bin/python` on a free port, from an empty moto table, and waits until `/config.json` says `dev: true` and `/dev/mail` answers. It never touches port 8787, so it can run beside `pnpm dev` and beside other runs. The browser uses `http://localhost:<port>`: passkeys refuse `127.0.0.1`.

Needs: `.venv` (`pnpm install --frozen-lockfile && pnpm py:setup`). `requirements-dev.txt` pins Playwright and `py:setup` installs its Chromium, so a fresh `.venv` runs every journey. Under a Python without Playwright, `drive.py` re-runs itself with `.venv/bin/python`. If the browser lives elsewhere, set `PLAYWRIGHT_BROWSERS_PATH`.

## Doctor

`doctor --out <dir>` boots the server, launches Chromium and checks that Bienvenida renders. Run it first whenever a journey fails before step 1. "Chromium could not start" or "Playwright is not installed" is an environment gap: install per the printed fix and rerun. Never report the browser as "not permitted" without running this.

## Drive

Real handles, all in `web/app.js`: routes `#/` (Inicio), `#/historial`, `#/nuevo`, `#/cuenta`, `#/bienvenida`, deal `#/trato/<id>`, invite `#deal=<id>&invite=<token>`. Fields `#nombre #correo #clave #titulo #monto #fotos #acepto #pase #buscar`; buttons by accessible name (`Crear cuenta`, `Firmar trato`, `Simular pago (solo servidor local)`, `Ya lo tengo, mostrar QR`, `Confirmar con el código`). Prefer roles and names over CSS. Two people are two browser contexts (`Run.phone()`); a passkey phone gets a CDP virtual authenticator. Wait on what the user sees (`expect`), never on a fixed sleep: the app polls the API every 3 s.

Drive the real path. Pay with the app's own "Simular pago" button (it calls `POST /dev/pay/<dealId>`, the bank-app stand-in); do not set state through the API or storage. To cover a new feature, add a journey function to `drive.py` and a row in `features/README.md`; copy `pay_release` for a two-person flow.

## Evidence

Under `--out <dir>/<journey>/`: numbered `NN-tag.png` screenshots, `NN-tag.aria.txt` ARIA snapshots, `result.json` (steps, verdict, JS errors), `FAIL-<n>.png` for each phone on failure; `<dir>/server.log` has every API call with its status. A proof is the journey output (every step `ok`, `PASS`) plus the screenshots you cite. Money checks read a second view: after release, Historial says "Recibiste tu dinero." and Cuenta shows reputation 1. Everything runs on moto and FakePey: no AWS, no pey, no real money. A step that cannot run is reported FAIL with its reason, never skipped or weakened.

## Cleanup

`drive.py` stops the server it started (its own process group, never by name) and keeps `--out`. Remove the evidence dir yourself when done. A killed run can leave its server: find it with `pgrep -af dev_server.py`, and kill only the pid printed in that run's first line.
