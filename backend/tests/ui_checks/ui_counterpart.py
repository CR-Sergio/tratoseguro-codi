# pyright: reportMissingImports=false
"""F-23: the buyer's invite screen shows the seller's record.
Run: OUT=.agents/runs/F-23-ui python3 backend/tests/ui_checks/ui_counterpart.py"""

from __future__ import annotations

import re
import sys

from harness import Ctx, create_deal, leave_tour, run, session, sign
from playwright.sync_api import Page, expect


def seller_with_account(c: Ctx) -> Page:
    ctx = c.browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="es-MX")
    ctx.set_default_timeout(15000)
    page = ctx.new_page()
    c.watch(page)
    cdp = ctx.new_cdp_session(page)
    cdp.send("WebAuthn.enable")
    cdp.send(
        "WebAuthn.addVirtualAuthenticator",
        {
            "options": {
                "protocol": "ctap2",
                "transport": "internal",
                "hasResidentKey": True,
                "hasUserVerification": True,
                "isUserVerified": True,
            }
        },
    )
    page.goto(c.server.base)
    page.get_by_role("button", name="Crear cuenta", exact=True).click()
    page.fill("#nombre", "Vendedora")
    page.check("#acepto-privacidad")
    page.get_by_role("button", name="Crear con huella o cara").click()
    leave_tour(page)
    expect(page.get_by_role("heading", name="Hola, Vendedora")).to_be_visible()
    return page


def release_one(c: Ctx, seller: Page) -> None:
    deal_id, d = create_deal(c, seller)
    sign(seller)
    _, buyer = c.phone()
    buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
    expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
    sign(buyer)
    buyer.get_by_role("button", name=re.compile("Simular pago")).click()
    expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
    for i in range(3):
        buyer.check(f"#c{i}")
    buyer.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
    expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
    seller.fill("#pase", (buyer.locator("details p.mono").text_content() or "").strip())
    seller.get_by_role("button", name="Confirmar con el código").click()
    expect(seller.get_by_text("Recibes $1,500")).to_be_visible()


def main() -> int:
    with session() as c:

        def invite_screen() -> str | None:
            seller = seller_with_account(c)
            release_one(c, seller)
            deal_id, d = create_deal(c, seller, "Guitarra Yamaha", "900")
            _, buyer = c.phone()
            buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
            expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
            expect(buyer.locator("#otra-parte")).to_contain_text("1 trato cerrado sin disputa")
            expect(buyer.locator("#otra-parte")).to_contain_text("Esto no comprueba su identidad.")
            c.shot(buyer, "buyer-invite-screen")
            sign(buyer)
            seller.reload()
            expect(seller.locator("#otra-parte")).to_contain_text("Entró solo con el enlace")
            c.shot(seller, "seller-deal-screen")
            return None

        return run({"buyer sees the seller's record on the invite screen": invite_screen}, c)


if __name__ == "__main__":
    sys.exit(main())
