#!/bin/sh
# Creates .venv with the pinned Python toolchain (ruff, pytest, hypothesis, moto, aws-cdk-lib, Playwright) and installs its Chromium.
# Idempotent. The logic lives in tools/setup-py.ts (`pnpm py:setup`), which also runs on Windows.
set -eu
exec node tools/setup-py.ts
