"""Negative controls (`pnpm py:full`): prove each enforcer rejects the mistake it exists for.

Each control edits one real file, runs the gate that should catch it, expects a non-zero exit and a
message, then restores the file byte for byte. Each runs the real gate step (tools/check_py.py), so
it also proves the gate surfaces the message. Run by `pnpm check:full`; output goes to EVIDENCE.md.
"""

from __future__ import annotations

import hashlib
import os
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

TRANSITION = Path("backend/trato/domain/transition.py")
STACK = Path("infra/stack.py")
PY = f'"{Path(sys.executable).as_posix()}"'  # the venv interpreter; Windows has no python3

IN_CONTROL = "NEGATIVE_CONTROL_RUNNING"  # set for a control's gate: it must see the mutation, not heal it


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


def _backup(c: Control) -> Path:
    """Where the original lives while its mutation is in the file (outside the repo)."""
    key = hashlib.sha256(str(c.path.resolve()).encode()).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"negctl-{key}.orig"


def _hash_file(backup: Path) -> Path:
    return backup.with_suffix(".sha256")


def heal(controls: tuple[Control, ...] = CONTROLS) -> list[Path]:
    """Put back any file a killed control left mutated: `new` present and `old` absent, or a backup left."""
    healed: list[Path] = []
    for c in controls:
        if not c.path.exists():
            continue
        backup = _backup(c)
        text = c.path.read_text(encoding="utf-8")
        if backup.exists():
            original = backup.read_bytes()
            current = c.path.read_bytes()
            hash_file = _hash_file(backup)
            mutated = hash_file.read_text().strip() if hash_file.exists() else ""
            if current == original:
                pass
            elif hashlib.sha256(current).hexdigest() == mutated:
                c.path.write_bytes(original)
                print(f"healed {c.path}: a killed run of '{c.name}' left its mutation; original put back")  # noqa: T201
                healed.append(c.path)
            else:
                print(  # noqa: T201
                    f"WARNING {c.path}: a killed run of '{c.name}' left a copy, but the file changed after the kill; "
                    "left as it is, stale copy deleted. Check it with `git diff`."
                )
            backup.unlink()
            hash_file.unlink(missing_ok=True)
        elif c.new and c.new in text and c.old not in text:
            c.path.write_text(text.replace(c.new, c.old), encoding="utf-8")
            print(f"healed {c.path}: found the mutation of '{c.name}'; original put back")  # noqa: T201
            healed.append(c.path)
    return healed


def _raise_exit(signum: int, _frame: object) -> None:
    raise SystemExit(128 + signum)  # unwinds through run()'s finally, which restores the file


def run(c: Control) -> bool:
    original = c.path.read_bytes()
    text = original.decode("utf-8")
    if text.count(c.old) != 1:
        print(f"FAIL {c.name}: anchor not found once in {c.path}; update the control.")  # noqa: T201
        return False
    names = ("SIGTERM", "SIGINT", "SIGHUP")  # SIGHUP does not exist on Windows
    previous = {n: signal.signal(getattr(signal, n), _raise_exit) for n in names if hasattr(signal, n)}
    backup = _backup(c)
    try:
        mutated = text.replace(c.old, c.new).encode()
        backup.write_bytes(original)
        _hash_file(backup).write_text(hashlib.sha256(mutated).hexdigest())
        c.path.write_bytes(mutated)
        r = subprocess.run(  # noqa: S602
            c.command, shell=True, capture_output=True, text=True, check=False, env={**os.environ, IN_CONTROL: "1"}
        )
    finally:
        c.path.write_bytes(original)
        backup.unlink(missing_ok=True)
        _hash_file(backup).unlink(missing_ok=True)
        for n, handler in previous.items():
            signal.signal(getattr(signal, n), handler)
    out = r.stdout + r.stderr
    line = next((ln.strip() for ln in out.splitlines() if c.expect in ln), "")
    ok = r.returncode != 0 and line != ""
    print(f"{'ok  ' if ok else 'FAIL'} {c.name}: `{c.command}` exit {r.returncode}")  # noqa: T201
    print(f"     {line[:220] if line else out[-400:]}")  # noqa: T201
    return ok


def main() -> int:
    heal()
    results = [run(c) for c in CONTROLS]
    print(f"{sum(results)} of {len(results)} negative controls rejected")  # noqa: T201
    subprocess.run([sys.executable, "tools/check_py.py", "synth"], capture_output=True, check=False)  # clean cdk.out
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
