#!/bin/sh
# Creates .venv with the pinned Python toolchain (ruff, pytest, hypothesis, moto, aws-cdk-lib).
# Idempotent: does nothing when the venv already matches requirements-dev.txt.
set -eu
PY=$(command -v python3.13 || command -v python3)
[ -x .venv/bin/python ] || "$PY" -m venv .venv
if ! cmp -s requirements-dev.txt .venv/.installed 2>/dev/null; then
  .venv/bin/pip install -q -r requirements-dev.txt
  cp requirements-dev.txt .venv/.installed
fi
