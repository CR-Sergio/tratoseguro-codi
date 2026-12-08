"""Historial's money notice tells the truth about a payment that arrived after the deal ended."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "web" / "app.js"
SCRIPT = """
import { readFileSync } from "node:fs";
const src = readFileSync(process.argv[1], "utf8");
const move = src.slice(src.indexOf("const MOVE = {"), src.indexOf("};", src.indexOf("const MOVE = {")) + 2);
const start = src.indexOf("function whereMoney(d) {");
const where = src.slice(start, src.indexOf("\\nfunction historyCard", start));
const { MOVE, whereMoney } = new Function(`${move}\\n${where}\\nreturn { MOVE, whereMoney };`)();
const d = JSON.parse(process.argv[2]);
console.log(JSON.stringify({ notice: whereMoney(d), labels: d.movements.map((m) => MOVE[m.reason] ?? "Movimiento") }));
"""


def card(status: str, movements: list[dict[str, str]]) -> dict[str, object]:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    deal = {"role": "BUYER", "status": status, "movements": movements}
    out = subprocess.run(  # noqa: S603
        [node, "--input-type=module", "-e", SCRIPT, str(APP), json.dumps(deal)],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


@pytest.mark.parametrize("status", ["CANCELLED", "EXPIRED"])
def test_late_payment_is_not_called_no_money_moved(status: str) -> None:
    pending = card(status, [{"reason": "LATE_FUNDS", "amount": "50.00"}])
    assert "No se movió dinero" not in str(pending["notice"])
    assert "Se devuelve solo" in str(pending["notice"])
    done = card(status, [{"reason": "LATE_FUNDS", "amount": "50.00"}, {"reason": "LATE_REFUND", "amount": "50.00"}])
    assert "ya se devolvió" in str(done["notice"])
    assert done["labels"] == ["Pago tardío, regresa a quien pagó", "Pago tardío devuelto"]


def test_cancelled_without_money_still_says_so() -> None:
    assert card("CANCELLED", [])["notice"] == "El trato se canceló. No se movió dinero."
