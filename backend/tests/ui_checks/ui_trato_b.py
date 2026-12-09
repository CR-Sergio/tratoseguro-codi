# pyright: reportMissingImports=false
"""F-40: Historial and the deal screens in the Ilustrado style: colors and groups, the padlock face by state,
the handover with the typed pass, and the calm endings. Screenshots in light and dark go to OUT."""

from __future__ import annotations

import json
import re
import sys

from harness import Ctx, create_deal, guest, run, session
from playwright.sync_api import Page, expect
from ui_cuenta import phone, sign_up


def sign(page: Page) -> None:
    page.check("#acepto")
    page.get_by_role("button", name="Firmar trato").click()


def ink(page: Page, token: str) -> str:
    """A token resolved to the color the browser paints with, so a border can be compared to it."""
    return page.evaluate(
        "t => { const e = document.createElement('i'); e.style.color = `var(--${t})`; document.body.append(e);"
        " const c = getComputedStyle(e).color; e.remove(); return c; }",
        token,
    )


def flow(c: Ctx, scheme: str, results: dict[str, str | None]) -> None:
    base = c.server.base
    tag = scheme
    me_ctx, me = phone(c, scheme)
    sign_up(c, me, "Ana Ilustrada", f"ana-{scheme}@example.com")
    create_deal(c, me, "Guitarra Yamaha", "3200")
    sign(me)  # I sell this one and nobody has joined it yet

    _, seller = phone(c, scheme)
    guest(c, seller)
    deal_id, d = create_deal(c, seller, "Bici de montaña", "4300")
    sign(seller)
    me.goto(f"{base}/#deal={deal_id}&invite={d['invite']}")
    sign(me)

    def pay_and_wait() -> str | None:
        expect(me.get_by_role("heading", name="Paga con CoDi")).to_be_visible()
        expect(me.get_by_text("Dinero simulado").or_(me.locator("#aviso-demo"))).to_have_count(1)
        expect(me.locator(".qr-hero .qr")).to_be_visible()
        expect(me.locator("[data-cara=esperando]").first).to_be_visible()
        c.shot(me, f"F-40-pay-{tag}")
        expect(seller.get_by_role("heading", name="Los dos firmaron")).to_be_visible(timeout=20000)
        expect(seller.locator(".arco-foto[data-cara=esperando]")).to_be_visible()
        expect(seller.get_by_text("Esperando pago", exact=True)).to_be_visible()
        c.shot(seller, f"F-40-wait-{tag}")
        return None

    results[f"{tag}: the frame says esperando in words before the payment"] = _try(pay_and_wait)

    def historial_colors() -> str | None:
        me.goto(base + "/#/historial")
        expect(me.get_by_role("heading", name="Historial")).to_be_visible()
        buy = me.locator("article[data-rol=compra]", has_text="Bici de montaña")
        sell = me.locator("article[data-rol=vende]", has_text="Guitarra Yamaha")
        expect(buy).to_be_visible()
        expect(sell).to_be_visible()
        expect(me.locator("[data-grupo=en-marcha] article")).to_have_count(2)
        expect(me.locator("[data-grupo=terminados]")).to_have_count(0)
        expect(buy).to_contain_text("TÚ COMPRAS")
        expect(sell).to_contain_text("TÚ VENDES")
        got_buy = buy.evaluate("e => getComputedStyle(e).borderTopColor")
        got_sell = sell.evaluate("e => getComputedStyle(e).borderTopColor")
        if got_buy != ink(me, "rosa"):
            return f"buying border is {got_buy}, not rosa"
        if got_sell != ink(me, "azul"):
            return f"selling border is {got_sell}, not azul"
        c.shot(me, f"F-40-historial-{tag}")
        return None

    results[f"{tag}: Historial groups a buying and a selling deal with their colors"] = _try(historial_colors)

    def custody_then_handover() -> str | None:
        me.goto(f"{base}/#/trato/{deal_id}")
        me.get_by_role("button", name=re.compile("Simular pago")).click()
        expect(me.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
        expect(me.locator("[data-cara=custodia]").first).to_be_visible()
        expect(me.get_by_text("En custodia", exact=True)).to_be_visible()
        expect(seller.locator(".arco-foto[data-cara=custodia]")).to_be_visible(timeout=20000)
        expect(seller.get_by_text("En custodia", exact=True)).to_be_visible()
        expect(seller.locator("#pase")).to_be_visible()
        c.shot(seller, f"F-40-scan-{tag}")
        for i in range(3):
            me.check(f"#c{i}")
        me.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
        expect(me.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
        c.shot(me, f"F-40-handover-{tag}")
        # A second tab of the same buyer shows a new pass: the first tab's QR dies and says so.
        again = me_ctx.new_page()
        c.watch(again)
        again.goto(f"{base}/#/trato/{deal_id}")
        for i in range(3):
            again.check(f"#c{i}")
        again.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
        expect(again.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
        expect(me.locator("#toast")).to_contain_text("Ese QR ya no sirve", timeout=20000)
        code = (again.locator("details p.mono").text_content() or "").strip()
        again.close()
        seller.fill("#pase", code)
        seller.get_by_role("button", name="Confirmar con el código").click()
        expect(seller.get_by_role("heading", name=re.compile(r"Recibes \$4,300"))).to_be_visible()
        expect(seller.locator("[data-cara=liberado]")).to_be_visible()
        expect(seller.get_by_text("LIBERADO", exact=False).first).to_be_visible()
        expect(me.get_by_role("heading", name=re.compile("Quien vende recibió"))).to_be_visible(timeout=20000)
        note = me.locator("#toast")
        if note.is_visible() and "Ese QR ya no sirve" in (note.text_content() or ""):
            return "the buyer's closed deal says the QR stopped working, though the handover just used it"
        c.shot(me, f"F-40-cerrado-{tag}")
        return None

    results[f"{tag}: custodia, the typed pass and liberado"] = _try(custody_then_handover)

    def historial_done() -> str | None:
        me.goto(base + "/#/historial")
        done = me.locator("[data-grupo=terminados] article[data-rol=compra]", has_text="Bici de montaña")
        expect(done).to_be_visible()
        expect(done.get_by_text("Liberado", exact=True)).to_be_visible()
        expect(me.locator("[data-grupo=en-marcha] article[data-rol=vende]", has_text="Guitarra Yamaha")).to_be_visible()
        return None

    results[f"{tag}: a finished deal moves to Terminados"] = _try(historial_done)

    def cancelled() -> str | None:
        me.goto(base + "/#/nuevo")
        create_deal(c, me, "Cámara usada", "900")
        me.get_by_role("button", name="Cancelar trato").click()
        me.get_by_role("button", name="Sí, cancelar").click()
        expect(me.get_by_role("heading", name="Trato cancelado")).to_be_visible()
        expect(me.locator("[data-cara=reembolsado]")).to_be_visible()
        expect(me.get_by_role("link", name="Crear otro trato")).to_be_visible()
        c.shot(me, f"F-40-cancelado-{tag}")
        return None

    results[f"{tag}: a cancelled deal shows a calm face and Crear otro trato"] = _try(cancelled)

    def expired() -> str | None:
        """The dev server fires no timers, so the same deal is served as Expired to this page only."""
        _, other = phone(c, scheme)
        guest(c, other)
        eid, _ = create_deal(c, other, "Libro viejo", "300")

        def as_expired(route) -> None:
            r = route.fetch()
            body = json.loads(r.text())
            body.update(state="Expired", status="EXPIRED")
            route.fulfill(response=r, body=json.dumps(body))

        other.route(re.compile(r"/deals/[0-9a-f]{32}$"), as_expired)
        other.goto(base + "/#/")
        other.goto(f"{base}/#/trato/{eid}")
        expect(other.get_by_role("heading", name="Este trato venció")).to_be_visible()
        expect(other.locator("[data-cara=reembolsado]")).to_be_visible()
        expect(other.get_by_role("link", name="Crear otro trato")).to_be_visible()
        c.shot(other, f"F-40-vencido-{tag}")
        return None

    results[f"{tag}: an expired deal shows a calm face and Crear otro trato"] = _try(expired)


def _try(fn) -> str | None:
    try:
        return fn()
    except Exception as e:  # a crash is a FAIL with its reason
        return f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"


def main() -> int:
    with session() as c:
        results: dict[str, str | None] = {}
        for scheme in ("light", "dark"):
            try:
                flow(c, scheme, results)
            except Exception as e:
                results[f"{scheme}: setup"] = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
        return run({name: (lambda why=why: why) for name, why in results.items()}, c)


if __name__ == "__main__":
    sys.exit(main())
