"""Negative controls (`pnpm py:full`): prove each enforcer rejects the mistake it exists for.

Each control edits one real file, runs the gate that should catch it, expects a non-zero exit and a
message, then restores the file byte for byte. Each runs the real gate step (tools/check_py.py), so
it also proves the gate surfaces the message. Run by `pnpm check:full`; output goes to EVIDENCE.md.
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TRANSITION = Path("backend/trato/domain/transition.py")
STACK = Path("infra/stack.py")
PY = f'"{Path(sys.executable).as_posix()}"'  # the venv interpreter; Windows has no python3


@dataclass(frozen=True)
class Control:
    name: str
    path: Path
    old: str
    new: str
    command: str
    expect: str


CONTROLS = (
    Control(
        "domain reads the clock",
        TRANSITION,
        "import hashlib\n",
        "import hashlib\nimport time\n",
        f"{PY} tools/check_py.py purity",
        "imports 'time'",
    ),
    Control(
        "a state is missing from the match",
        TRANSITION,
        "        case Settling():\n            return _settling(deal, s, inp, ctx)\n",
        "",
        f"{PY} tools/check_py.py pyright",
        'Argument of type "Settling" cannot be assigned to parameter "arg" of type "Never"',
    ),
    Control(
        "a wildcard case swallows new inputs",
        TRANSITION,
        "        case Propose() | Sign() | ChargeIssued() | IssueHandoverPass() | ConfirmHandover():\n"
        "            return _reject(s, inp)\n        case _:\n            assert_never(inp)",
        "        case _:\n            return _reject(s, inp)",
        f"{PY} tools/check_py.py purity",
        "swallows variants",
    ),
    Control(
        "release pays the seller twice",
        Path("backend/trato/domain/settle.py"),
        "    shares: tuple[tuple[Party, Mxn], ...] = (",
        "    to_seller = to_seller + to_seller\n    shares: tuple[tuple[Party, Mxn], ...] = (",
        f"{PY} tools/check_py.py pytest",
        "FAILED",
    ),
    Control(
        "the terms hash leaves out the clause text",
        TRANSITION,
        'terms["contract"] = canonical(t.contract)',
        'terms["contract"] = canonical(replace(t.contract, clauses=()))',
        f"{PY} tools/check_py.py pytest",
        "FAILED",
    ),
    Control(
        "post() builds an unbalanced ledger transaction",
        Path("backend/trato/domain/ledger.py"),
        "(Entry(debit, Mxn(total)), *legs)",
        "(Entry(debit, Mxn(total + 1)), *legs)",
        f"{PY} tools/check_py.py pytest",
        "sums to 1 centavos, not 0",
    ),
    Control(
        "the web app uses a color outside the design system",
        Path("web/styles.css"),
        "html { background: var(--papel); }",
        "html { background: #00FF00; }",
        f"{PY} tools/check_py.py design",
        "raw color",
    ),
    Control(
        "a Node custom resource enters the stack",
        STACK,
        "            encryption=s3.BucketEncryption.S3_MANAGED,\n        )\n",  # the web bucket: its block ends here
        "            encryption=s3.BucketEncryption.S3_MANAGED,\n"
        "            auto_delete_objects=True,\n            removal_policy=RemovalPolicy.DESTROY,\n        )\n",
        f"{PY} tools/check_py.py synth bounty",
        "Lambda runtime 'nodejs",
    ),
)


def run(c: Control) -> bool:
    original = c.path.read_bytes()
    text = original.decode("utf-8")
    if text.count(c.old) != 1:
        print(f"FAIL {c.name}: anchor not found once in {c.path}; update the control.")  # noqa: T201
        return False
    try:
        c.path.write_bytes(text.replace(c.old, c.new).encode())
        r = subprocess.run(c.command, shell=True, capture_output=True, text=True, check=False)  # noqa: S602
    finally:
        c.path.write_bytes(original)
    out = r.stdout + r.stderr
    line = next((ln.strip() for ln in out.splitlines() if c.expect in ln), "")
    ok = r.returncode != 0 and line != ""
    print(f"{'ok  ' if ok else 'FAIL'} {c.name}: `{c.command}` exit {r.returncode}")  # noqa: T201
    print(f"     {line[:220] if line else out[-400:]}")  # noqa: T201
    return ok


def main() -> int:
    results = [run(c) for c in CONTROLS]
    print(f"{sum(results)} of {len(results)} negative controls rejected")  # noqa: T201
    subprocess.run([sys.executable, "tools/check_py.py", "synth"], capture_output=True, check=False)  # clean cdk.out
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
