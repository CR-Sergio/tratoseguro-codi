# pyright: reportMissingImports=false
"""F-19: the demo notice shows on Inicio and on the pay screen only when config.json says demo: true."""

from __future__ import annotations

import json
import sys

from harness import Ctx, create_deal, guest, run, session, sign
from playwright.sync_api import BrowserContext, expect


def with_demo(ctx: BrowserContext, demo: bool) -> None:
    def patch(route):
        body = {**route.fetch().json(), "demo": demo}
        route.fulfill(content_type="application/json", body=json.dumps(body))

    ctx.route("**/config.json", patch)


def main() -> int:
    with session() as c:
        notice = "#aviso-demo"

        def home(demo: bool) -> str | None:
            ctx, p = c.phone()
            with_demo(ctx, demo)
            guest(c, p)
            p.goto(c.server.base + "/#/")
            if demo:
                expect(p.locator(notice)).to_be_visible()
                expect(p.locator(notice)).to_contain_text("transferencias CoDi reales")
                c.shot(p, "demo-notice-inicio")
            else:
                expect(p.locator(notice)).to_be_hidden()
            return None

        def pay(c: Ctx = c) -> str | None:
            _, seller = c.phone()
            guest(c, seller)
            deal_id, d = create_deal(c, seller)
            sign(seller)
            ctx, buyer = c.phone()
            with_demo(ctx, True)
            buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
            expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
            sign(buyer)
            expect(buyer.get_by_role("heading", name="Paga con CoDi")).to_be_visible()
            expect(buyer.locator(notice)).to_be_visible()
            c.shot(buyer, "demo-notice-pay")
            return None

        return run(
            {
                "notice on Inicio when demo is true": lambda: home(True),
                "no notice on Inicio when demo is false": lambda: home(False),
                "notice on the pay screen when demo is true": pay,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
