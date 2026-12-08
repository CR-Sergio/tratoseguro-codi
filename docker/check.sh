#!/bin/sh
# Runs the gate (pnpm check:fast) inside the image built from this checkout.
cd "$(dirname "$0")" || exit 1
exec docker compose run --rm --build app pnpm check:fast
