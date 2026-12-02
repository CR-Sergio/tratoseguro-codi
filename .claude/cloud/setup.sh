#!/bin/sh
# Paste into the cloud environment's "Setup script" field (claude.ai/code → environment).
# It runs once per environment snapshot, before Claude Code starts, from /home/user and not
# from the repo, so it cd's into the clone first. Panel env vars do not reach this script.
# If it fails anyway, the SessionStart hook installs dependencies and prints a WARNING.
set -eu
cd /home/user/tratoseguro-codi
corepack enable
COREPACK_ENABLE_DOWNLOAD_PROMPT=0 pnpm install --frozen-lockfile
sh .claude/cloud/py.sh
