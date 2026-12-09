# pyright: reportMissingImports=false
"""F-25: the app never offers a step that cannot work. Toast above the tab bar, "Cancelar cambio", "Quitar correo"
only when the server allows it, and the price confirmation without the form's own button.
Screenshots go to $OUT (default .agents/runs/B-4-ui); run with OUT=.agents/runs/F-25-ui/after."""

from __future__ import annotations

import sys

from harness import Ctx, guest, leave_tour, open_section, run, session
from playwright.sync_api import BrowserContext, Page, expect

PASSWORD = "una-clave-larga-42"


def reader(ctx: BrowserContext, page: Page) -> None:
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


def code_for(c: Ctx, to: str) -> str:
    mails = [m for m in c.server.get("/dev/mail")["mail"] if m["to"] == to]
    return mails[-1]["code"]


def type_code(page: Page, code: str) -> None:
    boxes = page.locator("input[inputmode=numeric]")
    for i, digit in enumerate(code):
        boxes.nth(i).fill(digit)
    page.get_by_role("button", name="Confirmar correo", exact=True).click()


def passkey_then_email(c: Ctx, email: str) -> Page:
    """A passkey-first account that added its email afterwards: its passkey is older than the email."""
    ctx, p = c.phone()
    reader(ctx, p)
    p.goto(c.server.base)
    p.get_by_role("button", name="Crear cuenta", exact=True).click()
    p.fill("#nombre", "Pablo")
    p.check("#acepto-privacidad")
    p.get_by_role("button", name="Crear con huella o cara").click()
    leave_tour(p)
    expect(p.get_by_role("heading", name="Hola, Pablo")).to_be_visible()
    p.goto(c.server.base + "/#/cuenta")
    open_section(p, "seguridad")
    p.fill("#correo", email)
    p.fill("#clave", PASSWORD)
    p.get_by_role("button", name="Agregar correo", exact=True).click()
    p.get_by_role("button", name="Confirmar con mi huella").click()
    expect(p.get_by_text("Te mandamos un código")).to_be_visible()
    type_code(p, code_for(c, email))
    expect(p.locator("#reputacion-etiqueta")).to_be_visible()
    return p


def email_born(c: Ctx, email: str) -> Page:
    _, p = c.phone()
    p.goto(c.server.base)
    p.get_by_role("button", name="Crear cuenta", exact=True).click()
    p.fill("#nombre", "Olga")
    p.fill("#correo", email)
    p.fill("#clave", PASSWORD)
    p.check("#acepto-privacidad")
    p.get_by_role("button", name="Crear cuenta", exact=True).click()
    expect(p.get_by_role("heading", name="Revisa tu correo")).to_be_visible()
    type_code(p, code_for(c, email))
    leave_tour(p)
    expect(p.get_by_role("heading", name="Hola, Olga")).to_be_visible()
    p.goto(c.server.base + "/#/cuenta")
    expect(p.locator("#reputacion-etiqueta")).to_be_visible()
    return p


def main() -> int:
    with session() as c:
        base = c.server.base
        pablo = passkey_then_email(c, "pablo@ejemplo.test")
        olga = email_born(c, "olga@ejemplo.test")

        def toast_clears_tabs() -> str | None:
            open_section(olga, "perfil")
            olga.fill("#nombre", "Olga Dos")
            olga.get_by_role("button", name="Guardar nombre").click()
            toast = olga.locator("#toast")
            expect(toast).to_be_visible()
            c.shot(olga, "1-toast-over-tabs")
            t, tabs = toast.bounding_box(), olga.locator("#tabs").bounding_box()
            if t is None or tabs is None:
                return "toast or tab bar has no box"
            gap = tabs["y"] - (t["y"] + t["height"])
            return None if gap >= 0 else f"toast overlaps the tab bar by {-gap:.0f}px"

        def toast_without_tabs() -> str | None:
            _, g = c.phone()
            g.goto(base + "/#/bienvenida")
            expect(g.locator("#tabs")).to_be_hidden()
            return None

        def cancel_link_step() -> str | None:
            olga.goto(base + "/#/cuenta")
            open_section(olga, "seguridad")
            olga.get_by_role("button", name="Cambiar correo", exact=True).click()
            olga.fill("#correo", "marta@ejemplo.test")
            olga.fill("#clave", "clave-nueva-larga-55")
            olga.get_by_role("button", name="Cambiar correo", exact=True).click()
            olga.get_by_label("Tu contraseña de ahora").fill(PASSWORD)
            olga.locator("form").get_by_role("button", name="Cambiar correo", exact=True).last.click()
            expect(olga.get_by_text("Revisa tu correo de ahora")).to_be_visible()
            c.shot(olga, "2a-cancel-after-link")
            olga.get_by_role("button", name="Cancelar cambio").click()
            expect(olga.locator("#toast")).to_contain_text("El enlace que te mandamos deja de servir en una hora.")
            expect(olga.get_by_role("button", name="Cambiar correo", exact=True)).to_be_visible()
            expect(olga.get_by_role("button", name="Cancelar cambio")).to_have_count(0)
            expect(olga.locator("#correo")).to_have_count(0)
            c.shot(olga, "2b-cuenta-after-cancel")
            return None

        def cancel_code_step() -> str | None:
            pablo.goto(base + "/#/cuenta")
            open_section(pablo, "seguridad")
            pablo.get_by_role("button", name="Cambiar correo", exact=True).click()
            pablo.fill("#correo", "luz@ejemplo.test")
            pablo.fill("#clave", "clave-nueva-larga-55")
            pablo.get_by_role("button", name="Cambiar correo", exact=True).click()
            pablo.get_by_role("button", name="Usar mi huella").click()
            expect(pablo.get_by_text("Te mandamos un código")).to_be_visible()
            c.shot(pablo, "2c-cancel-after-code")
            pablo.get_by_role("button", name="Cancelar cambio").click()
            expect(pablo.locator("#toast")).to_contain_text("deja de servir")
            expect(pablo.get_by_role("button", name="Cambiar correo", exact=True)).to_be_visible()
            expect(pablo.locator("#correo")).to_have_count(0)
            return None

        def remove_only_when_allowed() -> str | None:
            pablo.goto(base + "/#/cuenta")
            open_section(pablo, "seguridad")
            expect(pablo.get_by_role("button", name="Cambiar correo", exact=True)).to_be_visible()
            c.shot(pablo, "3a-cuenta-can-remove")
            if pablo.get_by_role("button", name="Quitar correo").count() != 1:
                return "passkey older than the email: Quitar correo is missing"
            olga.goto(base + "/#/cuenta")
            open_section(olga, "seguridad")
            expect(olga.get_by_role("button", name="Cambiar correo", exact=True)).to_be_visible()
            c.shot(olga, "3b-cuenta-cannot-remove")
            if olga.get_by_role("button", name="Quitar correo").count() != 0:
                return "an account born with its email still offers Quitar correo"
            expect(olga.locator("#sin-quitar-correo")).to_contain_text("Cambiar correo")
            return None

        def price_confirmation() -> str | None:
            _, g = c.phone()
            guest(c, g)
            g.goto(base + "/#/nuevo/general")
            g.fill("#titulo", "Guitarra Yamaha")
            g.fill("#monto", "0,50")
            g.get_by_role("button", name="Crear trato").click()
            expect(g.locator("#confirma-precio")).to_be_visible()
            c.shot(g, "4-price-confirmation")
            if g.get_by_role("button", name="Crear trato", exact=True).is_visible():
                return "the form's Crear trato shows next to the confirmation"
            g.get_by_role("button", name="Corregir el precio").click()
            expect(g.get_by_role("button", name="Crear trato", exact=True)).to_be_visible()
            g.get_by_role("button", name="Crear trato", exact=True).click()
            g.get_by_role("button", name="Sí, crear el trato").click()
            g.wait_for_url(lambda u: "#/trato/" in u)
            return None

        return run(
            {
                "1a the toast sits above the tab bar": toast_clears_tabs,
                "1b no tab bar on Bienvenida": toast_without_tabs,
                "2a cancel while waiting for the link": cancel_link_step,
                "2b cancel while waiting for the code": cancel_code_step,
                "3 Quitar correo only when the server allows it": remove_only_when_allowed,
                "4 the price confirmation shows only its own choices": price_confirmation,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
