"""B-4 defects 1-3: crafted and own links. Prints PASS or FAIL per defect; exit 1 on any FAIL."""

from __future__ import annotations

import sys

from harness import create_deal, guest, run, session, stored
from playwright.sync_api import expect  # pyright: ignore[reportMissingImports]


def main() -> int:
    with session() as c:
        base = c.server.base

        def d1() -> str | None:
            """A crafted old-style #deal=<id>&t=x link must not replace the token a guest seller saved."""
            _, p = c.phone()
            guest(c, p)
            deal_id, d = create_deal(c, p)
            p.goto(f"{base}/#deal={deal_id}&t=x")
            p.wait_for_timeout(1200)
            p.goto(f"{base}/#/trato/{deal_id}")
            expect(p.get_by_text("Tú vendes").first).to_be_visible()
            now = stored(p)[deal_id]["token"]
            return None if now == d["token"] else "the saved seller token was replaced by the link"

        def d2() -> str | None:
            """The seller opening their own invite on the same phone keeps the invite for the real buyer."""
            _, seller = c.phone()
            guest(c, seller)
            deal_id, d = create_deal(c, seller)
            link = f"{base}/#deal={deal_id}&invite={d['invite']}"
            seller.goto(link)
            expect(seller.get_by_role("heading", name="Esta invitación es para quien compra")).to_be_visible(
                timeout=8000
            )
            c.shot(seller, "seller-own-invite")
            if stored(seller)[deal_id]["role"] != "SELLER":
                return "the seller became the buyer"
            _, buyer = c.phone()
            buyer.goto(link)
            try:
                expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible(timeout=8000)
            except AssertionError:
                return "the real buyer was told the invite was used"
            status, body = c.server.api("POST", f"/deals/{deal_id}/join", {"invite": "x" * 32}, d["token"])
            return None if status == 403 and body.get("error") == "OWN_DEAL" else f"server join as seller gave {status}"

        def d3() -> str | None:
            """A crafted invite link steers no request to another route."""
            _, p = c.phone()
            guest(c, p)
            deal_id, _ = create_deal(c, p)
            seen: list[str] = []
            p.on(
                "request", lambda r: seen.append(r.url.replace(base, "")) if "/me/" in r.url or "%2F" in r.url else None
            )
            evil = f"..%2Fme%2Fdeals%2F{deal_id}%2Fhide%3F"
            for crafted in (
                f"#deal={evil}&invite=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
                f"#deal={deal_id}&invite=..%2F..%2Fme",
                f"#deal={deal_id.upper()}&invite=AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            ):
                p.goto(base + "/" + crafted)
                p.wait_for_timeout(300)
                p.reload()
                expect(p.get_by_role("heading", name="Este enlace no es válido")).to_be_visible(timeout=8000)
            return None if not seen else f"requests went to {seen}"

        return run(
            {
                "1 legacy ?t= link keeps the saved token": d1,
                "2 seller's own invite is refused": d2,
                "3 crafted link makes no foreign request": d3,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
