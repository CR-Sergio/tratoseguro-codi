# pyright: reportMissingImports=false
"""F-18: the seller cancels before anyone pays; the buyer's invite then shows the cancelled screen."""

from __future__ import annotations

import sys

from harness import create_deal, guest, run, session
from playwright.sync_api import Page, expect


def main() -> int:
    with session() as c:
        base = c.server.base

        def cancel_then_invite() -> str | None:
            _, seller = c.phone()
            guest(c, seller)
            deal_id, d = create_deal(c, seller)
            seller.get_by_role("button", name="Cancelar trato").click()
            expect(seller.get_by_text("la invitación deja de funcionar")).to_be_visible()
            c.shot(seller, "cancel-confirm")
            seller.get_by_role("button", name="Sí, cancelar").click()
            expect(seller.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(seller.get_by_text("Cancelaste este trato.")).to_be_visible()
            c.shot(seller, "cancel-done")
            _, buyer = c.phone()
            buyer.goto(f"{base}/#deal={deal_id}&invite={d['invite']}")
            expect(buyer.get_by_role("heading", name="Este trato se canceló")).to_be_visible()
            c.shot(buyer, "cancel-invite")
            return None if buyer.get_by_role("button", name="Firmar trato").count() == 0 else "buyer can still sign"

        def cancel_while_nothing_is_paid() -> str | None:
            _, seller = c.phone()
            guest(c, seller)
            deal_id, d = create_deal(c, seller)
            seller.check("#acepto")
            seller.get_by_role("button", name="Firmar trato").click()
            _, buyer = c.phone()
            buyer.goto(f"{base}/#deal={deal_id}&invite={d['invite']}")
            expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
            buyer.check("#acepto")
            buyer.get_by_role("button", name="Firmar trato").click()
            expect(seller.get_by_role("heading", name="Los dos firmaron")).to_be_visible(timeout=20000)
            c.shot(seller, "cancel-awaiting-funds")
            expect(buyer.get_by_role("button", name="Cancelar trato")).to_be_visible()
            seller.get_by_role("button", name="Cancelar trato").click()
            expect(seller.get_by_text("el dinero se devuelve solo")).to_be_visible()
            c.shot(seller, "cancel-awaiting-funds-confirm")
            seller.get_by_role("button", name="Sí, cancelar").click()
            expect(seller.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(buyer.get_by_role("heading", name="Trato cancelado")).to_be_visible(timeout=20000)
            return None

        def sign_both() -> tuple[str, Page, Page]:
            _, seller = c.phone()
            guest(c, seller)
            deal_id, d = create_deal(c, seller)
            seller.check("#acepto")
            seller.get_by_role("button", name="Firmar trato").click()
            _, buyer = c.phone()
            buyer.goto(f"{base}/#deal={deal_id}&invite={d['invite']}")
            buyer.check("#acepto")
            buyer.get_by_role("button", name="Firmar trato").click()
            expect(seller.get_by_role("heading", name="Los dos firmaron")).to_be_visible(timeout=20000)
            return deal_id, seller, buyer

        def no_cancel_once_part_is_paid() -> str | None:
            deal_id, seller, buyer = sign_both()
            expect(seller.get_by_role("button", name="Cancelar trato")).to_be_visible()
            status, _ = c.server.api("POST", f"/dev/paylate/{deal_id}?amount=0.01")
            if status != 200:
                return f"partial payment failed: {status}"
            seller.reload()
            buyer.reload()
            expect(buyer.get_by_text("RECIBIDO")).to_be_visible(timeout=20000)
            c.shot(buyer, "cancel-hidden-after-partial-payment")
            shown = (
                seller.get_by_role("button", name="Cancelar trato").count()
                + buyer.get_by_role("button", name="Cancelar trato").count()
            )
            return None if shown == 0 else "Cancelar trato shows with money received"

        def payment_after_cancel_is_told() -> str | None:
            deal_id, seller, buyer = sign_both()
            seller.get_by_role("button", name="Cancelar trato").click()
            seller.get_by_role("button", name="Sí, cancelar").click()
            expect(buyer.get_by_role("heading", name="Trato cancelado")).to_be_visible(timeout=20000)
            status, _ = c.server.api("POST", f"/dev/paylate/{deal_id}")
            if status != 200:
                return f"late payment failed: {status}"
            buyer.reload()
            expect(buyer.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(buyer.get_by_text("ya se devolvió a quien pagó")).to_be_visible()
            c.shot(buyer, "cancel-late-payment")
            if buyer.get_by_text("No se movió dinero").count():
                return "the screen still says no money moved"
            return None

        return run(
            {
                "seller cancels; the invite shows the cancelled screen": cancel_then_invite,
                "either party cancels a signed deal while nothing is paid": cancel_while_nothing_is_paid,
                "cancel is hidden once part of the amount is paid": no_cancel_once_part_is_paid,
                "a payment after the cancel is told, not hidden": payment_after_cancel_is_told,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
