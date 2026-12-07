# pyright: reportMissingImports=false
"""F-20: the closing receipt, on screen and in print layout, for each party, after a release and after a refund.
Run: OUT=.agents/runs/F-20-ui python3 backend/tests/ui_checks/ui_receipt.py"""

from __future__ import annotations

import re
import sys
import time

from harness import Ctx, Server, create_deal, funded_deal, guest, run, session, sign
from playwright.sync_api import Page, expect

HASH = re.compile(r"^[0-9a-f]{64}$")


def contract_hash(c: Ctx) -> tuple[str, Page, Page, str]:
    """A funded deal; returns (deal id, seller, buyer, the full hash the contract screen showed)."""
    _, seller = c.phone()
    guest(c, seller)
    deal_id, d = create_deal(c, seller)
    expect(seller.locator("#huella")).to_have_text(HASH)
    shown = seller.locator("#huella").inner_text()
    sign(seller)
    _, buyer = c.phone()
    buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
    expect(buyer.locator("#huella")).to_have_text(shown)
    sign(buyer)
    buyer.get_by_role("button", name=re.compile("Simular pago")).click()
    expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
    return deal_id, seller, buyer, shown


def open_receipt(page: Page, shown: str) -> None:
    page.reload()
    page.get_by_role("link", name="Ver comprobante").click()
    expect(page.locator("#huella")).to_have_text(shown)


def print_layout(c: Ctx, page: Page, name: str) -> None:
    c.shot(page, f"{name}-screen")
    page.emulate_media(media="print")
    expect(page.get_by_role("button", name="Guardar o imprimir")).to_be_hidden()
    expect(page.locator("header.barra")).to_be_hidden()
    page.screenshot(path=str(c.shot_path(f"{name}-print")), full_page=True)
    page.pdf(path=str(c.shot_path(name, "pdf")), format="A4")
    page.emulate_media(media="screen")


def main() -> int:
    with session() as c:

        def released() -> str | None:
            deal_id, seller, buyer, shown = contract_hash(c)
            for i in range(3):
                buyer.check(f"#c{i}")
            buyer.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
            expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
            code = (buyer.locator("details p.mono").text_content() or "").strip()
            seller.fill("#pase", code)
            seller.get_by_role("button", name="Confirmar con el código").click()
            expect(seller.get_by_role("heading", name=re.compile("Recibes"))).to_be_visible()
            for who, page in (("seller", seller), ("buyer", buyer)):
                open_receipt(page, shown)
                expect(page.get_by_text("Se liberó a quien vende")).to_be_visible()
                expect(page.get_by_text("Firma · quien vende")).to_be_visible()
                print_layout(c, page, f"receipt-released-{who}")
            stranger = c.server.api("GET", f"/deals/{deal_id}")[1]
            return None if "receipt" not in stranger else "a stranger got the receipt"

        first = run({"released: both parties read the same full hash; print layout hides buttons": released}, c)
    lapse = Server("backend/tests/ui_checks/lapse_server.py", {"MEETUP_MS": "6000"})
    with session(lapse) as c:

        def refunded() -> str | None:
            deal_id, seller, buyer = funded_deal(c)
            for _ in range(40):
                if c.server.api("POST", f"/dev/lapse/{deal_id}")[1].get("result") == "Applied":
                    break
                time.sleep(0.5)
            else:
                return "the meetup timer never lapsed the deal"
            for page in (buyer, seller):
                page.reload()
                page.get_by_role("link", name="Ver comprobante").click()
                expect(page.get_by_text("Se reembolsó a quien compra")).to_be_visible()
                expect(page.locator("#huella")).to_have_text(HASH)
            print_layout(c, buyer, "receipt-refunded-buyer")
            print_layout(c, seller, "receipt-refunded-seller")
            return None

        second = run({"refunded: both parties read the receipt; print layout": refunded}, c)
    return first or second


if __name__ == "__main__":
    sys.exit(main())
