"""A killed negative control never leaves its mutation in the code (B-8)."""

from __future__ import annotations

import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import negative_controls
from negative_controls import Control

TOOLS = Path(__file__).resolve().parents[1]
ORIGINAL = "def pay():\n    return total\n"
MUTATED = "def pay():\n    return total + 1\n"

CHILD = """
import sys
from pathlib import Path
import negative_controls as nc
p = Path(sys.argv[1])
c = nc.Control("kill me", p, "return total\\n", "return total + 1\\n", "sleep 30", "never")
sys.exit(0 if nc.run(c) else 1)
"""


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP])
def test_a_signal_puts_the_file_back_and_exits_non_zero(tmp_path: Path, sig: signal.Signals) -> None:
    target = tmp_path / "ledger.py"
    target.write_text(ORIGINAL)
    child = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", CHILD, str(target)],
        cwd=TOOLS,
        env={"PYTHONPATH": str(TOOLS), "PATH": "/usr/bin:/bin"},
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        while target.read_text() != MUTATED and time.monotonic() < deadline:
            time.sleep(0.05)
        assert target.read_text() == MUTATED, "the control never wrote its mutation"
        time.sleep(0.3)  # let the child reach its subprocess wait
        child.send_signal(sig)
        code = child.wait(timeout=20)
    finally:
        if child.poll() is None:
            child.kill()
    assert target.read_text() == ORIGINAL, "the mutation stayed in the file after the signal"
    assert code != 0


def test_a_leftover_mutation_is_healed_and_the_message_names_the_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "ledger.py"
    target.write_text(MUTATED)
    control = Control("leftover", target, "return total\n", "return total + 1\n", "true", "x")

    heal = getattr(negative_controls, "heal", None)
    assert heal is not None, "negative_controls has no heal()"
    heal((control,))

    assert target.read_text() == ORIGINAL
    assert str(target) in capsys.readouterr().out


def test_a_clean_file_is_left_alone(tmp_path: Path) -> None:
    target = tmp_path / "ledger.py"
    target.write_text(ORIGINAL)
    control = Control("clean", target, "return total\n", "return total + 1\n", "true", "x")
    heal = getattr(negative_controls, "heal", None)
    assert heal is not None, "negative_controls has no heal()"
    heal((control,))
    assert target.read_text() == ORIGINAL


def test_a_stale_copy_does_not_overwrite_newer_work(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import hashlib

    target = tmp_path / "ledger.py"
    control = Control("stale", target, "return total\n", "return total + 1\n", "true", "x")
    # A killed run left its copy and the hash of its mutated bytes ...
    backup = negative_controls._backup(control)  # pyright: ignore[reportPrivateUsage]
    backup.write_text(ORIGINAL)
    backup.with_suffix(".sha256").write_text(hashlib.sha256(MUTATED.encode()).hexdigest())
    # ... then someone edited the file before the next gate run.
    newer = ORIGINAL + "# newer work\n"
    target.write_text(newer)

    try:
        negative_controls.heal((control,))
        out = capsys.readouterr().out
        assert target.read_text() == newer, "heal() overwrote work done after the kill"
        assert not backup.exists(), "the stale copy was kept"
        assert not backup.with_suffix(".sha256").exists(), "the stale hash was kept"
        assert str(target) in out
        assert "git diff" in out
    finally:
        backup.unlink(missing_ok=True)
        backup.with_suffix(".sha256").unlink(missing_ok=True)
