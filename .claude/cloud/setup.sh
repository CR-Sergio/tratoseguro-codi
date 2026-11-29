#!/bin/sh
# Paste into the cloud environment's "Setup script" field (claude.ai/code → environment).
# Runs once per environment snapshot, before Claude Code starts, from the repo root.
# Panel env vars do not reach this script; the SessionStart hook handles per-session state.
set -eu
corepack enable
pnpm install --frozen-lockfile
sh .claude/cloud/db.sh
