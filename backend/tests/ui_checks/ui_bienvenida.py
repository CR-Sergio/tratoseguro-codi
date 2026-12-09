"""F-34: Bienvenida for a signed-out person, the first-run tour for an account, and the pop-up that remembers "no more".
Run: python3 backend/tests/ui_checks/ui_bienvenida.py   Screenshots (light and dark) go to .agents/runs/F-34-ui/."""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("OUT", str(Path(__file__).resolve().parents[3] / ".agents/runs/F-34-ui"))

from harness import Ctx, create_deal, guest, open_section, run, session
from playwright.sync_api import BrowserContext, Page, expect

PASSWORD = "una-clave-larga-42"
BIENVENIDA = "Tu dinero, bien cuidado"
POPUP = "Listo, ya sabes cómo va"


def heading(page: Page, name: str):
    return page.get_by_role("heading", name=name, exact=True)


def button(page: Page, name: str):
    return page.get_by_role("button", name=name, exact=True)


def code_for(c: Ctx, to: str) -> str:
    return [m for m in c.server.get("/dev/mail")["mail"] if m["to"] == to][-1]["code"]


def sign_up(c: Ctx, page: Page, name: str, email: str) -> None:
    page.goto(c.server.base)
    button(page, "Crear cuenta").click()
    page.fill("#nombre", name)
    page.fill("#correo", email)
    page.fill("#clave", PASSWORD)
    page.check("#acepto-privacidad")
    button(page, "Crear cuenta").click()
    expect(heading(page, "Revisa tu correo")).to_be_visible()
    boxes = page.locator("input[inputmode=numeric]")
    for i, digit in enumerate(code_for(c, email)):
        boxes.nth(i).fill(digit)
    button(page, "Confirmar correo").click()


def sign_in(page: Page, email: str) -> None:
    button(page, "Iniciar sesión").click()
    page.fill("#correo", email)
    page.fill("#clave", PASSWORD)
    button(page, "Entrar").click()


def sign_out(page: Page) -> None:
    page.goto(page.url.split("#")[0] + "#/cuenta")
    button(page, "Cerrar sesión").click()
    expect(button(page, "Iniciar sesión")).to_be_visible()


def tour_is_showing(page: Page) -> None:
    expect(button(page, "Saltar")).to_be_visible()
    expect(page.get_by_text("1 de 4", exact=True)).to_be_visible()


def inicio_is_showing(page: Page, name: str) -> None:
    expect(heading(page, f"Hola, {name}")).to_be_visible()
    expect(button(page, "Saltar")).to_have_count(0)


def phone(c: Ctx, scheme: str = "light") -> tuple[BrowserContext, Page]:
    ctx = c.browser.new_context(**{"viewport": {"width": 390, "height": 844}, "locale": "es-MX", "is_mobile": True,
                                   "has_touch": True, "color_scheme": scheme})  # fmt: skip
    ctx.set_default_timeout(15000)
    page = ctx.new_page()
    c.watch(page)
    return ctx, page


def checks(c: Ctx) -> dict:
    state: dict = {}

    def signed_out_sees_bienvenida() -> str | None:
        _, p = phone(c)
        p.goto(c.server.base)
        expect(heading(p, BIENVENIDA)).to_be_visible()
        for name in ("Crear cuenta", "Iniciar sesión", "Seguir sin cuenta"):
            expect(button(p, name)).to_be_visible()
        expect(p.get_by_text("Cómo funciona")).to_be_visible()
        expect(p.locator(".tres li")).to_have_count(3)
        boxes = [b.bounding_box() for b in p.get_by_role("button").all()]
        small = [b for b in boxes if b and b["height"] < 47.5]
        return None if not small else f"targets under 48px: {small}"

    def shots_light_and_dark() -> str | None:
        for scheme in ("light", "dark"):
            _, p = phone(c, scheme)
            p.goto(c.server.base)
            expect(heading(p, BIENVENIDA)).to_be_visible()
            c.shot(p, f"1-bienvenida-{scheme}")
            email = f"{scheme}@ejemplo.test"
            sign_up(c, p, "Ana Tema", email)
            tour_is_showing(p)
            button(p, "Siguiente").click()
            expect(p.get_by_text("2 de 4", exact=True)).to_be_visible()
            c.shot(p, f"2-recorrido-{scheme}")
            button(p, "Saltar").click()
            expect(heading(p, POPUP)).to_be_visible()
            c.shot(p, f"3-popup-{scheme}")
        return None

    def invitation_skips_bienvenida() -> str | None:
        _, seller = phone(c)
        guest(c, seller)
        deal_id, d = create_deal(c, seller)
        _, buyer = phone(c)
        buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
        expect(button(buyer, "Firmar trato")).to_be_visible()
        return None if heading(buyer, BIENVENIDA).count() == 0 else "Bienvenida showed on an invitation link"

    def new_account_sees_the_tour() -> str | None:
        _, p = phone(c)
        state["ctx"], state["page"] = _, p
        sign_up(c, p, "Ana", "ana@ejemplo.test")
        tour_is_showing(p)
        expect(p.locator("#tabs")).to_be_hidden()
        for step in range(1, 4):
            button(p, "Siguiente").click()
            expect(p.get_by_text(f"{step + 1} de 4", exact=True)).to_be_visible()
        expect(button(p, "Listo")).to_be_visible()
        return None

    def saltar_opens_the_popup() -> str | None:
        p = state["page"]
        p.reload()
        tour_is_showing(p)
        box = button(p, "Saltar").bounding_box()
        assert box is not None and box["x"] < 120 and box["y"] < 120, f"Saltar is not at the top left: {box}"
        button(p, "Saltar").click()
        dialog = p.get_by_role("dialog")
        expect(dialog).to_be_visible()
        expect(dialog.get_by_role("heading", name=POPUP)).to_be_visible()
        for name in ("No volver a repetir", "Ahora no", "Cerrar"):
            expect(button(dialog, name)).to_be_visible()
            box = button(dialog, name).bounding_box()
            assert box is not None and box["height"] >= 47.5 and box["width"] >= 47.5, f"{name} under 48px: {box}"
        expect(button(dialog, "No volver a repetir")).to_be_focused()
        return None

    def escape_closes_and_gives_focus_back() -> str | None:
        p = state["page"]
        p.keyboard.press("Escape")
        expect(p.get_by_role("dialog")).to_have_count(0)
        expect(p.locator("#app")).not_to_have_attribute("inert", "")
        inicio_is_showing(p, "Ana")
        return None

    def the_last_step_opens_the_popup_and_x_closes() -> str | None:
        p = state["page"]
        sign_out(p)
        sign_in(p, "ana@ejemplo.test")
        tour_is_showing(p)  # Escape did not say "never": the tour is back at the next sign-in
        for _ in range(3):
            button(p, "Siguiente").click()
        button(p, "Listo").click()
        expect(heading(p, POPUP)).to_be_visible()
        p.keyboard.press("Tab")
        p.keyboard.press("Tab")
        p.keyboard.press("Tab")
        p.keyboard.press("Tab")
        assert p.evaluate("document.activeElement.closest('[role=dialog]') !== null"), "focus left the dialog"
        button(p.get_by_role("dialog"), "Cerrar").click()
        inicio_is_showing(p, "Ana")
        return None

    def ahora_no_brings_it_back() -> str | None:
        p = state["page"]
        sign_out(p)
        sign_in(p, "ana@ejemplo.test")
        tour_is_showing(p)
        button(p, "Saltar").click()
        button(p, "Ahora no").click()
        inicio_is_showing(p, "Ana")
        sign_out(p)
        sign_in(p, "ana@ejemplo.test")
        tour_is_showing(p)
        return None

    def no_volver_keeps_it_away_in_a_new_context() -> str | None:
        p = state["page"]
        button(p, "Saltar").click()
        button(p, "No volver a repetir").click()
        inicio_is_showing(p, "Ana")
        _, other = phone(c)
        other.goto(c.server.base)
        sign_in(other, "ana@ejemplo.test")
        inicio_is_showing(other, "Ana")
        state["other"] = other
        return None

    def another_account_still_sees_it() -> str | None:
        _, p = phone(c)
        sign_up(c, p, "Beto", "beto@ejemplo.test")
        tour_is_showing(p)
        return None

    def ver_el_recorrido_otra_vez() -> str | None:
        p = state["other"]
        p.goto(c.server.base + "/#/cuenta")
        open_section(p, "ayuda")
        button(p, "Ver el recorrido otra vez").click()
        tour_is_showing(p)
        button(p, "Saltar").click()
        button(p, "Ahora no").click()
        expect(p.locator("#reputacion-etiqueta")).to_be_visible()
        return None

    return {
        "a signed-out person sees Bienvenida with its three-step Cómo funciona": signed_out_sees_bienvenida,
        "Bienvenida, a tour step and the pop-up, light and dark (screenshots)": shots_light_and_dark,
        "an invitation link skips Bienvenida": invitation_skips_bienvenida,
        "a new account sees the tour": new_account_sees_the_tour,
        "Saltar, at the top left, opens the pop-up with 48 px targets": saltar_opens_the_popup,
        "Escape closes the pop-up, and the tour is back at the next sign-in": escape_closes_and_gives_focus_back,
        "the last step opens the pop-up, focus stays inside, X closes it": the_last_step_opens_the_popup_and_x_closes,
        "Ahora no brings the tour back after signing out and in": ahora_no_brings_it_back,
        "No volver a repetir keeps it away, even in a new browser context": no_volver_keeps_it_away_in_a_new_context,
        "another account still gets the tour": another_account_still_sees_it,
        "Ver el recorrido otra vez works from Cuenta": ver_el_recorrido_otra_vez,
    }


def main() -> int:
    with session() as c:
        return run(checks(c), c)


if __name__ == "__main__":
    sys.exit(main())
