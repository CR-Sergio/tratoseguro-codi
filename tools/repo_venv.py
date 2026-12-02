"""Re-exec the current script under the repo's `.venv`, so `python3 <script>` works from any shell.

Used by `infra/app.py` (the CDK app) and `tools/check_py.py`. If the venv is missing it prints the
one setup command and exits, instead of failing later on a missing import.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
SETUP = "Run `sh .claude/cloud/py.sh` from the repo root (it creates .venv from requirements-dev.txt)."


def ensure_venv() -> None:
    python = VENV / "bin" / "python"
    if Path(sys.prefix).resolve() == VENV.resolve():
        return
    if not python.exists():
        print(f"{VENV} is missing. {SETUP}", file=sys.stderr)  # noqa: T201
        raise SystemExit(1)
    os.execv(str(python), [str(python), *sys.argv])  # noqa: S606 - the pinned interpreter, same argv
