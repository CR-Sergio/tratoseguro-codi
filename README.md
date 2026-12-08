# TratoSeguro CoDi

Escrow between strangers, paid with CoDi through the pey API: the buyer's money waits until the item
changes hands. A mobile-first PWA (`web/`) over Python 3.13 Lambdas, API Gateway, one DynamoDB table and
S3/CloudFront, deployed with AWS CDK (`infra/stack.py`). Architecture: `docs/hackathon/ARCHITECTURE.md`.

Everything below runs offline on fakes (moto for AWS, FakePey for pey): no AWS account, no pey key, no real money.

## Run it with Docker (Windows, macOS or Linux)

You need Docker Desktop (running) and git.

```
git clone https://github.com/CR-Sergio/tratoseguro-codi
cd tratoseguro-codi
docker/levantar.sh          # Windows: docker\levantar.cmd
```

The first build takes a few minutes. Then open **http://localhost:8787**. Use `localhost`, not
`127.0.0.1`: passkeys refuse IP addresses. Ctrl+C stops it; run the script again after a `git pull`.

- `docker/check.sh` (or `docker\check.cmd`) runs the gate, `pnpm check:fast`, inside the image.
- With the app up, `docker compose -f docker/compose.yaml exec app python3 .claude/skills/verify/drive.py all --out /tmp/ev`
  drives every user journey in Chromium.
- `MAX_AMOUNT_MXN=100 DEMO=1 docker/levantar.sh` shows the demo cap and notice.

VS Code or Codespaces: open the folder and choose "Reopen in Container" (`.devcontainer/`). It runs the
setup below; then `pnpm dev`.

## Run it without Docker

You need Python 3.13, Node 22.12 or newer (`engines` in `package.json`) and pnpm 10.28 (`corepack enable`).

```
pnpm install --frozen-lockfile
pnpm py:setup       # .venv from requirements-dev.txt, plus Chromium for drive.py
pnpm check:fast     # the gate
pnpm dev            # http://localhost:8787
```

`pnpm env:check` says what is missing. On Windows, `pnpm py:setup` prints the winget command for Python 3.13.

## Try a deal locally

1. Sign up (passkey, or email and password: the code shows up at http://localhost:8787/dev/mail).
2. Create a deal and sign it; open the invite in another browser profile as the buyer and sign.
3. **Simular pago** pays the CoDi QR (or `POST /dev/pay/<dealId>`). The buyer shows the one-use pass,
   the seller scans or types it, and the money is released.

One minute in `pnpm dev` stands in for one hour of the deal's deadlines.

## Dependencies are pinned

- Node: `pnpm-lock.yaml`, installed with `--frozen-lockfile`; pnpm itself via `packageManager`.
- Python: `requirements-dev.in` lists the direct dependencies; `requirements-dev.txt` pins every package,
  transitive ones included (its header says how to regenerate it).

Working on the code: `CLAUDE.md` (commands, where code goes, the rules and what enforces them).
