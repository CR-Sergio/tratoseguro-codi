# pyright: reportMissingImports=false
"""F-39: the contract screens. Pick what you sell, fill the guided form, read and sign the sealed contract,
find it in the receipt. Run: OUT=.agents/runs/F-39-ui python3 backend/tests/ui_checks/ui_contract.py"""

from __future__ import annotations

import re
import sys

from harness import Ctx, Server, guest, run, session, sign
from playwright.sync_api import Page, expect

GOOD_IMEI = "490154203237518"
BAD_IMEI = "490154203237517"  # one digit off: fails the check digit
IP = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|::1")
HASH = re.compile(r"^[0-9a-f]{64}$")
CARDS = ["Electrónica", "Boletos", "Bicicleta", "Otra cosa"]


def fill_electronics(page: Page, imei: str) -> None:
    page.fill("#f-brand", "Apple")
    page.fill("#f-model", "iPhone 13")
    page.fill("#f-imei_or_serial", imei)
    page.select_option("#f-condition", "GOOD")
    page.fill("#monto", "7000")


def shoot(c: Ctx, page: Page, name: str) -> None:
    """The screen in light and in dark."""
    for theme in ("papel", "noche"):
        page.evaluate(f"document.documentElement.setAttribute('data-tema', '{theme}')")
        c.shot(page, f"{name}-{'claro' if theme == 'papel' else 'oscuro'}")
    page.evaluate("document.documentElement.setAttribute('data-tema', 'papel')")


def seller_creates(c: Ctx) -> tuple[str, dict, Page]:
    _, seller = c.phone()
    guest(c, seller)
    seller.goto(c.server.base + "/#/nuevo/electronics")
    fill_electronics(seller, GOOD_IMEI)
    seller.get_by_role("button", name="Crear trato").click()
    seller.wait_for_url(re.compile(r"#/trato/[0-9a-f]{32}$"))
    deal_id = seller.url.rsplit("/", 1)[1]
    stored = seller.evaluate("JSON.parse(localStorage.getItem('tratoseguro:v1')).deals")[deal_id]
    return deal_id, stored, seller


def close_deal(c: Ctx, seller: Page, buyer: Page) -> None:
    """Both signed: the buyer pays, checks the item and shows the QR, the seller types its code."""
    buyer.get_by_role("button", name=re.compile("Simular pago")).click()
    expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
    for i in range(3):
        buyer.check(f"#c{i}")
    buyer.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
    expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
    code = (buyer.locator("details p.mono").text_content() or "").strip()
    seller.fill("#pase", code)
    seller.get_by_role("button", name="Confirmar con el código").click()
    expect(seller.get_by_role("heading", name=re.compile("Recibes"))).to_be_visible()


def open_receipt(page: Page) -> None:
    page.reload()
    page.get_by_role("link", name="Ver comprobante").click()
    expect(page.locator("#huella")).to_have_text(HASH)


def main() -> int:
    with session() as c:
        base = c.server.base

        def cards() -> str | None:
            _, p = c.phone()
            guest(c, p)
            p.goto(base + "/#/nuevo")
            for label in CARDS:
                expect(p.locator("a.elige", has_text=label)).to_be_visible()
            if p.locator("a.elige").count() != 4:
                return f"want 4 cards, got {p.locator('a.elige').count()}"
            if p.locator("a.elige svg.cand").count() != 4:
                return "each card shows the padlock next to its object"
            ink, paper = p.locator("#tabs a.tab-crear").evaluate(
                "e => [getComputedStyle(e).color, getComputedStyle(e).backgroundColor]"
            )
            if ink == paper:
                return f"the current Crear trato tab paints its label in its own background color, {ink}"
            shoot(c, p, "1-cards")
            for label, field in (
                ("Electrónica", "#f-imei_or_serial"),
                ("Boletos", "#f-event"),
                ("Bicicleta", "#f-serial"),
                ("Otra cosa", "#titulo"),
            ):
                p.goto(base + "/#/nuevo")
                p.locator("a.elige", has_text=label).click()
                expect(p.locator(field)).to_be_visible()
                expect(p.locator("#monto")).to_be_visible()
            return None

        def bad_imei_keeps_values() -> str | None:
            _, p = c.phone()
            guest(c, p)
            p.goto(base + "/#/nuevo/electronics")
            expect(p.get_by_text("Marca *#06# para verlo.", exact=True)).to_be_visible()
            expect(p.get_by_role("heading", name="El encuentro (opcional)")).to_be_visible()
            fill_electronics(p, BAD_IMEI)
            p.get_by_role("button", name="Crear trato").click()
            expect(p.locator("#e-imei_or_serial")).to_contain_text("IMEI no es válido")
            shoot(c, p, "2-electronics-error")
            kept = [
                p.input_value("#f-brand"),
                p.input_value("#f-model"),
                p.input_value("#f-imei_or_serial"),
                p.input_value("#f-condition"),
                p.input_value("#monto"),
            ]
            if kept != ["Apple", "iPhone 13", BAD_IMEI, "GOOD", "7000"]:
                return f"the refused form lost what was typed: {kept}"
            if "#/trato/" in p.url:
                return "a deal was created with a bad IMEI"
            p.fill("#f-imei_or_serial", GOOD_IMEI)
            p.get_by_role("button", name="Crear trato").click()
            p.wait_for_url(re.compile(r"#/trato/[0-9a-f]{32}$"))
            return None

        def links_are_refused() -> str | None:
            _, p = c.phone()
            guest(c, p)
            p.goto(base + "/#/nuevo/general")
            p.fill("#titulo", "Guitarra en www.ejemplo.com")
            p.fill("#monto", "500")
            p.get_by_role("button", name="Crear trato").click()
            expect(p.locator("#e-titulo")).to_contain_text("sin enlaces")
            p.fill("#titulo", "Guitarra Yamaha")
            p.fill("#f-notes", "Mira http://ejemplo.com")
            p.get_by_role("button", name="Crear trato").click()
            expect(p.locator("#e-notes")).to_contain_text("Quita la dirección web o el correo")
            if p.input_value("#titulo") != "Guitarra Yamaha" or p.input_value("#monto") != "500":
                return "the refused form lost what was typed"
            return None

        def sign_asks_for_both() -> str | None:
            deal_id, _, seller = seller_creates(c)
            expect(seller.get_by_role("heading", name="En pocas palabras")).to_be_visible()
            expect(seller.get_by_role("heading", name="El contrato completo")).to_be_visible()
            expect(seller.get_by_text("Escribe tu nombre completo", exact=True)).to_be_visible()
            expect(
                seller.get_by_text(
                    "Tu nombre queda en el contrato. También guardamos la IP y el dispositivo desde donde firmas."
                )
            ).to_be_visible()
            if seller.locator("ol.clausulas li").count() < 5:
                return "the sign screen shows no numbered clauses"
            shoot(c, seller, "3-sign")
            seller.get_by_role("button", name="Firmar trato").click()
            expect(seller.locator("#firma-error")).to_contain_text("Marca que leíste")
            seller.check("#acepto")
            seller.get_by_role("button", name="Firmar trato").click()
            expect(seller.locator("#firma-error")).to_contain_text("nombre completo")
            seller.uncheck("#acepto")
            seller.fill("#firma-nombre", "Ana Pérez")
            seller.get_by_role("button", name="Firmar trato").click()
            expect(seller.locator("#firma-error")).to_contain_text("Marca que leíste")
            status, view = c.server.api(
                "GET",
                f"/deals/{deal_id}",
                token=seller.evaluate("JSON.parse(localStorage.getItem('tratoseguro:v1')).deals")[deal_id]["token"],
            )
            return (
                None
                if status == 200 and not view.get("signedBy")
                else f"a refused sign reached the server: {view.get('signedBy')}"
            )

        def receipt_shows_the_contract() -> str | None:
            deal_id, d, seller = seller_creates(c)
            sign(seller, "Ana Pérez")
            _, buyer = c.phone()
            buyer.goto(f"{base}/#deal={deal_id}&invite={d['invite']}")
            expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
            shown = buyer.locator("#huella").inner_text()
            sign(buyer, "Luis Gómez")
            close_deal(c, seller, buyer)
            for who, page in (("seller", seller), ("buyer", buyer)):
                open_receipt(page)
                expect(page.get_by_text("Contrato de Electrónica, versión 1", exact=True)).to_be_visible()
                expect(page.locator("#huella")).to_have_text(shown)
                expect(page.get_by_text("como «Ana Pérez»")).to_be_visible()
                expect(page.get_by_text("como «Luis Gómez»")).to_be_visible()
                expect(page.get_by_text("marcó «Leí el trato y estoy de acuerdo»").first).to_be_visible()
                if IP.search(page.locator("body").inner_text()):
                    return f"an IP address shows on the {who} receipt"
                if page.get_by_text("iPhone 13 de").count() == 0 and page.get_by_text("Apple iPhone 13").count() == 0:
                    return f"the {who} receipt lacks the stored text"
            shoot(c, seller, "4-receipt")
            return None

        return run(
            {
                "four cards from the API, each opens its form": cards,
                "a bad IMEI shows its error and keeps the typed values": bad_imei_keeps_values,
                "a link in the title or in a text field is refused in Spanish": links_are_refused,
                "Firmar trato asks for the checkbox and the name": sign_asks_for_both,
                "the receipt shows version, hash and both typed names, no IP": receipt_shows_the_contract,
            },
            c,
        )


def legacy() -> int:
    """A deal proposed before contracts: its sign screen and receipt say the text is not part of the hash."""
    with session(Server("backend/tests/ui_checks/legacy_server.py")) as c:
        base = c.server.base

        def legacy_deal() -> str | None:
            status, made = c.server.api(
                "POST", "/deals", {"category": "LEGACY", "title": "Bici vieja", "amount": "800"}
            )
            if status != 201:
                return f"could not seed a legacy deal: {status} {made}"
            deal_id = made["dealId"]
            _, seller = c.phone()
            seller.goto(base + "/#/")
            seller.evaluate(
                "([id, s]) => localStorage.setItem('tratoseguro:v1', JSON.stringify({deals: {[id]: s}}))",
                [
                    deal_id,
                    {
                        "role": "SELLER",
                        "token": made["sellerToken"],
                        "invite": made["invite"],
                        "title": "Bici vieja",
                        "amount": "800.00",
                    },
                ],
            )
            seller.goto(f"{base}/#/trato/{deal_id}")
            seller.reload()
            expect(seller.get_by_text("Este texto no forma parte de la huella.")).to_be_visible()
            expect(seller.get_by_text("Condiciones de la app", exact=True)).to_be_visible()
            if seller.get_by_role("heading", name="En pocas palabras").count():
                return "a legacy deal shows a summary"
            c.shot(seller, "5-legacy-sign")
            sign(seller, "Ana Pérez")
            _, buyer = c.phone()
            buyer.goto(f"{base}/#deal={deal_id}&invite={made['invite']}")
            expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
            sign(buyer, "Luis Gómez")
            close_deal(c, seller, buyer)
            open_receipt(seller)
            expect(seller.get_by_text("Estas son las condiciones que la app mostraba al firmar.")).to_be_visible()
            return None

        return run({"a legacy deal says its text is not part of the hash": legacy_deal}, c)


if __name__ == "__main__":
    sys.exit(main() or legacy())
