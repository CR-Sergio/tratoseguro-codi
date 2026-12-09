# pyright: reportMissingImports=false
"""F-32: a whole dispute through the app. The seller reports from the scan screen, the buyer answers, a mediator
with a pinned virtual passkey rules from Mediación, and both parties see the outcome and the receipt. Cuenta keeps
the seller's "tratos cerrados sin disputa" at 0.
Run: python3 backend/tests/ui_checks/ui_dispute.py   (screenshots in .agents/runs/F-32-ui)"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("OUT", str(Path(__file__).resolve().parents[3] / ".agents/runs/F-32-ui"))
from harness import Ctx, Server, open_section, run, session
from playwright.sync_api import Page, expect
from ui_counterpart import seller_with_account
from ui_dispute_party import REPLY, SERVER, STATEMENT, answer, funded, report

NOTE = "La foto y la charla muestran la entrega"


def pin_mediator(c: Ctx, page: Page) -> None:
    status = page.evaluate(
        """async () => (await fetch("/dev/mediator", {method: "POST",
            headers: {"x-trato-session": JSON.parse(localStorage.getItem("tratoseguro:account")).session}})).status"""
    )
    assert status == 200, status


MEDIATOR_DEVICE = "dispositivo registrado como mediador"


def device(c: Ctx, source: Page, passkeys: bool) -> Page:
    stored = source.evaluate("localStorage.getItem('tratoseguro:account')")
    ctx = c.browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True, locale="es-MX")
    ctx.set_default_timeout(15000)
    if not passkeys:
        ctx.add_init_script("delete window.PublicKeyCredential;")
    ctx.add_init_script(f"localStorage.setItem('tratoseguro:account', {json.dumps(stored)});")
    page = ctx.new_page()
    c.watch(page)
    if passkeys:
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
    return page


def rule_from(page: Page, url: str) -> None:
    page.goto(url)
    page.reload()
    page.locator("[data-fallo=REFUND]").click()
    page.fill("#nota", NOTE)
    page.get_by_role("button", name="Confirmar con mi huella").click()


def main() -> int:
    with session(Server(SERVER)) as c:

        def journey() -> str | None:
            seller = seller_with_account(c)
            _, buyer = c.phone()
            deal_id, seller, buyer = funded(c, seller, buyer)
            report(seller)
            seller.get_by_role("button", name="Pedir revisión").click()
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()

            mediator = seller_with_account(c)
            pin_mediator(c, mediator)
            seller.goto(c.server.base + "/#/cuenta")
            expect(seller.locator("#reputacion-etiqueta")).to_be_visible()
            if seller.locator("#ir-mediacion").count():
                return "Cuenta offers Mediación to an account that is not a mediator"

            mediator.goto(c.server.base + "/#/cuenta")
            mediator.reload()
            open_section(mediator, "mediacion")
            expect(mediator.locator("#ir-mediacion")).to_be_visible()
            c.shot(mediator, "01-cuenta-with-mediacion")
            mediator.locator("#ir-mediacion").click()
            expect(mediator.get_by_role("heading", name="Mediación")).to_be_visible()
            waiting = mediator.locator("[data-grupo='Esperando respuesta']")
            expect(waiting).to_contain_text("Bici rodada 29")
            expect(mediator.locator("[data-grupo='Lista para decidir']")).not_to_contain_text("Bici rodada 29")
            expect(mediator.locator("[data-grupo='Resueltas']")).to_be_visible()
            c.shot(mediator, "02-mediacion")

            waiting.get_by_role("link").click()
            expect(mediator.locator("article[data-lado=SELLER]")).to_contain_text(STATEMENT)
            expect(mediator.get_by_text("Ambas partes leerán este motivo.")).to_be_visible()
            mediator.locator("[data-fallo=RELEASE]").click()
            mediator.fill("#nota", NOTE)
            mediator.get_by_role("button", name="Confirmar con mi huella").click()
            expect(mediator.locator("form [role=alert]")).to_contain_text("Quien compra todavía puede responder")
            c.shot(mediator, "03-caso-awaiting-answer")

            answer(buyer)
            mediator.goto(c.server.base + "/#/mediacion")
            ready = mediator.locator("[data-grupo='Lista para decidir']")
            expect(ready).to_contain_text("Bici rodada 29")
            ready.get_by_role("link").click()
            expect(mediator.locator("article[data-lado]")).to_have_count(2)
            expect(mediator.locator("article[data-lado=BUYER]")).to_contain_text(REPLY)
            mediator.get_by_role("button", name="Confirmar con mi huella").click()
            expect(mediator.locator("form [role=alert]")).to_contain_text("Elige a quién")
            alert = mediator.locator("form [role=alert]")
            mediator.locator("[data-fallo=RELEASE]").click()
            expect(alert).to_have_text("")
            mediator.get_by_role("button", name="Confirmar con mi huella").click()
            expect(alert).to_contain_text("Escribe el motivo")
            mediator.fill("#nota", NOTE)
            expect(alert).to_have_text("")
            c.shot(mediator, "04-caso-ready")
            mediator.get_by_role("button", name="Confirmar con mi huella").click()
            expect(mediator.locator("#decision")).to_have_text("Se liberó a quien vende.")
            expect(mediator.locator("#motivo")).to_have_text(NOTE)
            if mediator.locator("form").count():
                return "the ruling form stays after the ruling"
            c.shot(mediator, "05-caso-resuelto")
            mediator.goto(c.server.base + "/#/mediacion")
            expect(mediator.locator("[data-grupo='Resueltas']")).to_contain_text("Bici rodada 29")
            c.shot(mediator, "06-mediacion-resuelta")

            seller.goto(f"{c.server.base}/#/trato/{deal_id}")
            expect(seller.get_by_text("Recibes $1,500")).to_be_visible()
            expect(buyer.locator("#decision")).to_contain_text("El equipo decidió liberar el dinero a quien vende.")
            for page in (seller, buyer):
                expect(page.locator("#motivo")).to_contain_text(NOTE)
                page.get_by_role("link", name="Ver comprobante").click()
                expect(page.locator("#disputa")).to_contain_text("Lo decidió el equipo.")
                expect(page.locator("#disputa")).to_contain_text(NOTE)
            c.shot(seller, "07-seller-receipt")
            c.shot(buyer, "08-buyer-receipt")

            seller.goto(c.server.base + "/#/cuenta")
            open_section(seller, "tratos")
            expect(seller.locator("#reputacion")).to_have_text("0")
            expect(seller.get_by_text("tratos cerrados sin disputa")).to_be_visible()
            c.shot(seller, "09-seller-cuenta-zero")
            return None

        def cues() -> str | None:
            seller = seller_with_account(c)
            _, buyer = c.phone()
            deal_id, seller, buyer = funded(c, seller, buyer)
            report(seller)
            seller.get_by_role("button", name="Pedir revisión").click()
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            mediator = seller_with_account(c)
            pin_mediator(c, mediator)
            url = f"{c.server.base}/#/mediacion/{deal_id}"
            mediator.goto(url)
            mediator.reload()
            release, refund = mediator.locator("[data-fallo=RELEASE]"), mediator.locator("[data-fallo=REFUND]")
            expect(release.locator(".marca")).to_be_hidden()
            expect(refund.locator(".marca")).to_be_hidden()
            release.click()
            expect(release.locator(".marca")).to_be_visible()
            expect(refund.locator(".marca")).to_be_hidden()
            expect(release).to_have_attribute("aria-pressed", "true")
            c.shot(mediator, "10-choice-selected")
            refund.click()
            expect(refund.locator(".marca")).to_be_visible()
            expect(release.locator(".marca")).to_be_hidden()

            offline = device(c, mediator, passkeys=False)
            rule_from(offline, url)
            expect(offline.locator("form [role=alert]")).to_contain_text(MEDIATOR_DEVICE)
            c.shot(offline, "11-no-passkey-support")

            other = device(c, mediator, passkeys=True)
            rule_from(other, url)
            expect(other.locator("form [role=alert]")).to_contain_text(MEDIATOR_DEVICE)
            c.shot(other, "12-wrong-device")
            return None

        return run(
            {
                "seller reports, buyer answers, a mediator rules, both see it and the receipt": journey,
                "ruling form: choice mark, errors clear, passkey failures name the mediator device": cues,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
