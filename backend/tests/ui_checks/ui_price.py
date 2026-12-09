# pyright: reportMissingImports=false
"""B-4 defect 4: the price field reads "0,50" the Mexican way and asks before creating the deal."""

from __future__ import annotations

import sys

from harness import guest, run, session, stored
from playwright.sync_api import expect


def main() -> int:
    with session() as c:
        base = c.server.base
        _, p = c.phone()
        guest(c, p)
        posts: list[str] = []
        p.on("request", lambda r: posts.append(r.url) if r.method == "POST" and r.url.endswith("/deals") else None)

        def fill(amount: str) -> None:
            p.goto(base + "/#/nuevo/general")
            p.fill("#titulo", "Guitarra Yamaha")
            p.fill("#monto", amount)

        def created(amount: str, want: str, shot: str | None = None) -> str | None:
            fill(amount)
            p.get_by_role("button", name="Crear trato").click()
            expect(p.locator("#confirma-precio")).to_be_visible(timeout=5000)
            if shot:
                c.shot(p, shot)
            p.get_by_role("button", name="Sí, crear el trato").click()
            p.wait_for_url(lambda u: "#/trato/" in u)
            got = sorted(stored(p).values(), key=lambda s: -s["at"])[0]["amount"]
            return None if got in (want, want.rstrip("0")) else f"typed {amount!r}, deal amount is {got}"

        def ok_inputs() -> str | None:
            for typed, want in (("0,50", "0.50"), ("1,5", "1.50"), ("12,34", "12.34")):
                if why := created(typed, want, "price-confirmation" if typed == "0,50" else None):
                    return why
            return None

        def ambiguous() -> str | None:
            before = len(posts)
            for typed in ("1.234,5", "1,2,3", "0,500", "1.500", "12,"):
                fill(typed)
                p.get_by_role("button", name="Crear trato").click()
                expect(p.locator("#error-form")).not_to_be_empty(timeout=5000)
                if "números" not in (p.locator("#error-form").inner_text()):
                    return f"{typed!r}: no Spanish hint"
            return None if len(posts) == before else "an ambiguous price created a deal"

        def plain() -> str | None:
            fill("1500")
            p.get_by_role("button", name="Crear trato").click()
            p.wait_for_url(lambda u: "#/trato/" in u)
            return None

        return run(
            {
                "4a comma decimals are read and confirmed": ok_inputs,
                "4b ambiguous prices are refused with a hint": ambiguous,
                "4c a plain price still creates the deal at once": plain,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
