"""The Python half of the gate. `pnpm py:check` (in check:fast) and `pnpm py:full` (in check:full).

Re-execs under the repo's .venv, runs every step even after a failure, prints one line per step
with its time, and for each failure the tail of its output and how to fix it. Exit 1 if any failed.

    python3 tools/check_py.py              fast steps: lint, format, types, purity, pytest, synth, bounty
    python3 tools/check_py.py --full       slow steps: 5000-example properties, negative controls
    python3 tools/check_py.py pytest       only the steps whose name contains "pytest"
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass

import negative_controls
from repo_venv import ROOT, ensure_venv

TAIL_LINES = 40
# pytest cuts each `FAILED <test> - <message>` summary line to the terminal width, 80 without a terminal.
# A wide one keeps the message in the tail however many tests fail (B-6).
WIDE = (("COLUMNS", "300"),)
BIN = ROOT / "node_modules" / ".bin"
CMD = ".cmd" if os.name == "nt" else ""  # pnpm writes pyright.cmd and cdk.cmd on Windows
NODE_FIX = "Run `pnpm install --frozen-lockfile` (node_modules has pyright and the CDK CLI)."


@dataclass(frozen=True)
class Step:
    name: str
    cmd: list[str]
    fix: str
    needs: str | None = None  # skip when this step failed (the bounty audit reads synth's cdk.out)
    env: tuple[tuple[str, str], ...] = ()


def steps(py: str) -> tuple[list[Step], list[Step]]:
    fast = [
        Step("ruff lint", [py, "-m", "ruff", "check", "."], "Run `.venv/bin/ruff check --fix .`, then fix the rest."),
        Step("ruff format", [py, "-m", "ruff", "format", "--check", "."], "Run `.venv/bin/ruff format .`."),
        Step(
            "pyright",
            [str(BIN / f"pyright{CMD}")],
            "Fix the types above. reportMatchNotExhaustive means a new variant needs its own `case`. " + NODE_FIX,
        ),
        Step("domain purity", [py, "tools/domain_purity.py"], "Each line above names its fix."),
        Step(
            "design system",
            [py, "tools/design_system.py"],
            "Each line above names its fix; the manual is design/README.md.",
        ),
        Step(
            "pytest",
            [py, "-m", "pytest"],
            "Fix the code, not the test. Rerun one file: .venv/bin/pytest <path>.",
            env=WIDE,
        ),
        Step(
            "cdk synth",
            [str(BIN / f"cdk{CMD}"), "synth", "--quiet", "--no-notices"],
            "The CDK app is infra/app.py; it needs no AWS credentials. " + NODE_FIX,
        ),
        Step("bounty audit", [py, "tools/bounty_audit.py", "cdk.out"], "Each line above names its fix.", "cdk synth"),
    ]
    full = [
        Step(
            "properties x5000",
            [py, "-m", "pytest", "backend/tests/test_properties.py"],
            "Hypothesis printed the shortest failing input sequence above; add it as an example test.",
            env=(("HYPOTHESIS_PROFILE", "slow"), *WIDE),
        ),
        Step(
            "negative controls",
            [py, "tools/negative_controls.py"],
            "An enforcer stopped rejecting its mistake, or a control's anchor moved: update the control.",
        ),
    ]
    return fast, full


def run(step: Step, failed: set[str]) -> bool:
    if step.needs in failed:
        print(f"skip {step.name} (needs {step.needs})")  # noqa: T201
        failed.add(step.name)
        return False
    start = time.monotonic()
    try:
        r = subprocess.run(  # noqa: S603 - fixed argv
            step.cmd, cwd=ROOT, capture_output=True, text=True, check=False, env={**os.environ, **dict(step.env)}
        )
        code, out = r.returncode, (r.stdout + r.stderr).strip()
    except FileNotFoundError as e:
        code, out = 127, str(e)
    took = time.monotonic() - start
    lines = out.splitlines()
    last = next((ln for ln in reversed(lines) if ln.strip()), "")
    if code == 0:
        print(f"ok   {step.name} ({took:.1f}s)  {last.strip()[:120]}")  # noqa: T201
        return True
    failed.add(step.name)
    print(f"FAIL {step.name} ({took:.1f}s) exit {code}")  # noqa: T201
    print("\n".join(f"     {ln}" for ln in lines[-TAIL_LINES:]))  # noqa: T201
    print(f"     fix: {step.fix}")  # noqa: T201
    return False


def main(argv: list[str]) -> int:
    ensure_venv()
    if not os.environ.get(negative_controls.IN_CONTROL):  # a control's own gate run must see its mutation
        negative_controls.heal()  # a killed check:full may have left one behind
    fast, full = steps(sys.executable)
    chosen = full if "--full" in argv else fast
    only = [a for a in argv if not a.startswith("--")]
    if only:
        chosen = [s for s in fast + full if any(o in s.name for o in only)]
    failed: set[str] = set()
    results = [run(s, failed) for s in chosen]
    if not all(results):
        print(f"{len(failed)} of {len(chosen)} Python check(s) failed: {', '.join(sorted(failed))}")  # noqa: T201
    return 0 if all(results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
