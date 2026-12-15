# pyright: reportMissingImports=false
"""B-4 defects 5-8: ended session, stale handover QR, double tap, leaving a loading deal."""

from __future__ import annotations

import re
import sys

from harness import funded_deal, guest, run, session
from playwright.sync_api import Page, expect


def main() -> int:
    with session() as c:
        base = c.server.base

        def d5() -> str | None:
            """An ended session shows Spanish, signs the user out visibly and sends them to sign in."""
            _, p = c.phone()
            guest(c, p)
            p.evaluate("localStorage.setItem('tratoseguro:account', JSON.stringify({session:'caducada', name:'Ana'}))")
            p.goto(base + "/#/nuevo/general")
            p.fill("#titulo", "Guitarra Yamaha")
            p.fill("#monto", "1500")
            p.get_by_role("button", name="Crear trato").click()
            try:
                expect(p.get_by_text("Tu sesión terminó")).to_be_visible(timeout=8000)
            except AssertionError:
                return "no visible sign-out notice: " + p.locator("main, #app").first.inner_text()[:120].replace(
                    "\n", " | "
                )
            c.shot(p, "session-ended")
            body = p.locator("body").inner_text()
            if re.search(r"session|invalid|expired|the ", body):
                return "English API text on screen"
            return None if "#/bienvenida" in p.url else "not sent to sign in"

        def two_tabs() -> tuple[Page, Page, Page, str]:
            deal_id, seller, buyer = funded_deal(c)
            tab2 = buyer.context.new_page()
            c.watch(tab2)
            tab2.goto(f"{base}/#/trato/{deal_id}")
            return seller, buyer, tab2, deal_id

        def show_pass(p: Page) -> str:
            expect(p.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
            for i in range(3):
                p.check(f"#c{i}")
            p.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
            expect(p.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
            return (p.locator("details p.mono").text_content() or "").strip()

        def d6() -> str | None:
            """A QR replaced in another tab is not left on screen as if it still worked."""
            _seller, buyer, tab2, _ = two_tabs()
            first = show_pass(buyer)
            buyer.wait_for_timeout(3500)  # the first tab settles on this pass
            second = show_pass(tab2)
            buyer.bring_to_front()
            buyer.wait_for_timeout(4500)
            shown = buyer.locator("details p.mono")
            now = (shown.text_content() or "").strip() if shown.count() else ""
            if first == second:
                return "the second tab got the same pass; nothing to test"
            return None if now != first else "tab 1 still shows the replaced QR"

        def d7() -> str | None:
            """A double tap on Confirmar con el código sends one request."""
            _, seller, _ = funded_deal(c)
            sent: list[str] = []
            seller.on("request", lambda r: sent.append(r.url) if r.url.endswith("/handover") else None)
            seller.fill("#pase", "codigo-que-no-es")
            seller.get_by_role("button", name="Confirmar con el código").dblclick()
            seller.wait_for_timeout(1500)
            return None if len(sent) == 1 else f"{len(sent)} requests sent"

        def d8() -> str | None:
            """Leaving a deal screen while it loads throws nothing."""
            deal_id, _, buyer = funded_deal(c)
            before = len(c.errors)
            buyer.route(re.compile(r"/deals/[0-9a-f]{32}$"), lambda r: (buyer.wait_for_timeout(700), r.continue_()))
            buyer.goto(base + "/#/")
            buyer.goto(f"{base}/#/trato/{deal_id}")
            buyer.goto(base + "/#/historial")
            buyer.wait_for_timeout(2500)
            return None if len(c.errors) == before else c.errors[-1][:150]

        return run(
            {
                "5 ended session: Spanish, visible sign-out, sign-in": d5,
                "6 replaced handover QR is not left on screen": d6,
                "7 double tap sends once": d7,
                "8 leaving a loading deal throws nothing": d8,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
