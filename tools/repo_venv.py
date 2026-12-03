"""Re-exec the current script under the repo's `.venv`, so `python3 <script>` works from any shell.

Used by `infra/app.py` (the CDK app) and `tools/check_py.py`. If the venv is missing it prints the
one setup command and exits, instead of failing later on a missing import.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
SETUP = "Run `pnpm py:setup` from the repo root (it creates .venv from requirements-dev.txt)."
WINDOWS = os.name == "nt"


def ensure_venv() -> None:
    python = VENV / "Scripts" / "python.exe" if WINDOWS else VENV / "bin" / "python"
    if Path(sys.prefix).resolve() == VENV.resolve():
        return
    if not python.exists():
        print(f"{VENV} is missing. {SETUP}", file=sys.stderr)  # noqa: T201
        raise SystemExit(1)
    if WINDOWS:  # os.execv on Windows returns to the shell at once with exit 0; wait for the child
        env = {**os.environ, "PYTHONUTF8": "1"}
        raise SystemExit(subprocess.call([str(python), *sys.argv], env=env))  # noqa: S603 - same argv
    os.execv(str(python), [str(python), *sys.argv])  # noqa: S606 - the pinned interpreter, same argv
