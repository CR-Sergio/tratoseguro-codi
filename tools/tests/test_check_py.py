"""The gate's failure tail keeps each failure's message, however many tests fail (B-6)."""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import pytest

import check_py

MESSAGE = "ledger transaction FUNDING sums to 1 centavos, not 0"


def test_a_long_failure_list_still_shows_the_error_messages(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("COLUMNS", raising=False)  # a captured run has no terminal, as in CI and receipts
    many = "".join(
        f"def test_{i:02d}_a_deal_that_funds_and_releases_with_a_long_descriptive_name():\n"
        f"    raise ValueError({MESSAGE!r})\n\n"
        for i in range(60)
    )
    (tmp_path / "test_many.py").write_text(many)
    gate = next(s for s in check_py.steps(sys.executable)[0] if s.name == "pytest")

    assert not check_py.run(replace(gate, cmd=[*gate.cmd, str(tmp_path / "test_many.py")]), set())

    tail = capsys.readouterr().out
    assert MESSAGE in tail, "the tail shows test names only; the error messages were cut"
