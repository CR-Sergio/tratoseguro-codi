"""PeyPort over HTTPS (https://api.pey.mx, Bearer API key). Stdlib only, so Lambda needs no bundling.

pey sends amounts as JSON numbers in pesos: we parse them with Decimal, never float.
"""

from __future__ import annotations

import json
import urllib.request
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from trato.domain.money import Mxn, mxn_from_decimal, to_decimal
from trato.ports import PEY_MIN_QR_S, CreatedQr, PeyTransaction

BASE_URL = "https://api.pey.mx"

Send = Callable[[urllib.request.Request], bytes]


def _urlopen(req: urllib.request.Request) -> bytes:
    with urllib.request.urlopen(req, timeout=8) as resp:  # noqa: S310 - fixed https base URL
        body: bytes = resp.read()
        return body


class PeyHttp:
    def __init__(self, api_key: str, send: Send = _urlopen, base_url: str = BASE_URL) -> None:
        self._key, self._send, self._base = api_key, send, base_url

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self._base + path, data=data, method=method)  # noqa: S310 - https base URL
        req.add_header("Authorization", f"Bearer {self._key}")
        req.add_header("Content-Type", "application/json")
        parsed: dict[str, Any] = json.loads(self._send(req), parse_float=Decimal)
        return parsed

    def create_qr(self, amount: Mxn, concept: str, expiration_s: int, metadata: dict[str, str]) -> CreatedQr:
        body = {
            # pey wants a JSON number. repr(float) of a 2-decimal value prints those exact digits.
            "amount": float(to_decimal(amount)),
            "concept": concept[:40],
            "expiration": max(expiration_s, PEY_MIN_QR_S),
            "generateImage": True,
            "metadata": metadata,
        }
        r = self._call("POST", "/codi/qr", body)
        return CreatedQr(str(r["id"]), str(r["qrString"]), r.get("qrImage"))

    def get_transaction(self, transaction_id: str) -> PeyTransaction:
        r = self._call("GET", f"/transaction/{transaction_id}")
        status = "PAID" if r.get("status") == "PAID" else "PENDING"
        amount = mxn_from_decimal(Decimal(str(r["amount"])))
        payable = r.get("payableId")
        return PeyTransaction(str(r["id"]), status, amount, None if payable is None else str(payable))
