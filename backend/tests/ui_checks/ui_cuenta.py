"""F-35: Inicio and Cuenta in the Ilustrado look. Cuenta opens and closes by sections; Perfil saves the legal name, the
phone and the payout CLABE (asked with a password); the privacy notice has a page, a sign-up checkbox and a card.
Run: python3 backend/tests/ui_checks/ui_cuenta.py   Screenshots (light and dark) go to .agents/runs/F-35-ui/.
Every CLABE and phone here is synthetic."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("OUT", str(Path(__file__).resolve().parents[3] / ".agents/runs/F-35-ui"))

from harness import Ctx, Server, create_deal, guest, leave_tour, open_section, run, session, sign
from playwright.sync_api import BrowserContext, Page, expect

PASSWORD = "una-clave-larga-42"
CONTACT = "datos@ejemplo.test"
SECTIONS = ["perfil", "seguridad", "tratos", "avisos", "ayuda"]


def clabe_with_check(first17: str) -> str:
    weights = (3, 7, 1)
    total = sum(int(d) * weights[i % 3] % 10 for i, d in enumerate(first17))
    return first17 + str((10 - total % 10) % 10)


CLABE = clabe_with_check("01218000123456789")
OTHER_CLABE = clabe_with_check("07218000987654321")


def button(page: Page, name: str):
    return page.get_by_role("button", name=name, exact=True)


def phone(c: Ctx, scheme: str = "light") -> tuple[BrowserContext, Page]:
    ctx = c.browser.new_context(**{"viewport": {"width": 390, "height": 844}, "locale": "es-MX", "is_mobile": True,
                                   "has_touch": True, "color_scheme": scheme})  # fmt: skip
    ctx.set_default_timeout(15000)
    page = ctx.new_page()
    c.watch(page)
    return ctx, page


def code_for(c: Ctx, to: str) -> str:
    return [m for m in c.server.get("/dev/mail")["mail"] if m["to"] == to][-1]["code"]


def fill_sign_up(c: Ctx, page: Page, name: str, email: str) -> None:
    page.goto(c.server.base)
    button(page, "Crear cuenta").click()
    page.fill("#nombre", name)
    page.fill("#correo", email)
    page.fill("#clave", PASSWORD)


def confirm_email(c: Ctx, page: Page, email: str) -> None:
    expect(page.get_by_role("heading", name="Revisa tu correo")).to_be_visible()
    boxes = page.locator("input[inputmode=numeric]")
    for i, digit in enumerate(code_for(c, email)):
        boxes.nth(i).fill(digit)
    button(page, "Confirmar correo").click()


def sign_up(c: Ctx, page: Page, name: str, email: str) -> None:
    fill_sign_up(c, page, name, email)
    page.check("#acepto-privacidad")
    button(page, "Crear cuenta").click()
    confirm_email(c, page, email)
    leave_tour(page)
    expect(page.get_by_role("heading", name=f"Hola, {name}")).to_be_visible()


def account_without_notice(c: Ctx, name: str, email: str) -> Page:
    """An account made before the notice existed: created through the API, so nothing was accepted."""
    status, pending = c.server.api(
        "POST", "/auth/email/register", {"email": email, "password": PASSWORD, "displayName": name}
    )
    assert status == 202, (status, pending)
    code = code_for(c, email)
    status, made = c.server.api(
        "POST", "/auth/email/verify", {"email": email, "pendingId": pending["pendingId"], "code": code}
    )
    assert status == 200, (status, made)
    ctx, page = phone(c)
    stored = json.dumps({"session": made["session"], "name": name})
    ctx.add_init_script(f"localStorage.setItem('tratoseguro:account', {json.dumps(stored)});")
    return page


def go_cuenta(c: Ctx, page: Page) -> None:
    page.goto(c.server.base + "/#/cuenta")
    page.reload()
    expect(page.locator("#reputacion-etiqueta")).to_be_visible()


def checks(c: Ctx, no_contact: Server) -> dict:
    state: dict = {}

    def ana() -> Page:
        if "ana" not in state:
            _, page = phone(c)
            sign_up(c, page, "Ana", "ana@ejemplo.test")
            state["ana"] = page
        return state["ana"]

    def sections_open_and_close() -> str | None:
        page = ana()
        go_cuenta(c, page)
        found = page.locator("details.sec")
        if found.count() != len(SECTIONS):
            return f"expected {len(SECTIONS)} sections for a person who is not a mediator, found {found.count()}"
        for key in SECTIONS:
            section = page.locator(f'details[data-sec="{key}"]')
            if section.get_attribute("open") is not None:
                return f"{key} starts open"
            section.locator(":scope > summary").click()
            expect(section).to_have_attribute("open", "")
            section.locator(":scope > summary").click()
            if section.get_attribute("open") is not None:
                return f"{key} did not close"
        if page.locator('details[data-sec="mediacion"]').count():
            return "Mediación shows to someone who is not a mediator"
        expect(page.get_by_role("heading", name="Ana", exact=True)).to_be_visible()
        expect(page.locator("#reputacion-etiqueta")).to_have_text("0 tratos sin disputa")
        expect(button(page, "Cerrar sesión")).to_be_visible()
        return None

    def mediators_see_mediacion() -> str | None:
        _, page = phone(c)
        sign_up(c, page, "Marta", "marta@ejemplo.test")
        go_cuenta(c, page)
        status = page.evaluate(
            """async () => (await fetch("/dev/mediator", {method: "POST",
                headers: {"x-trato-session":
                    JSON.parse(localStorage.getItem("tratoseguro:account")).session}})).status"""
        )
        assert status == 200, status
        page.reload()
        open_section(page, "mediacion")
        expect(page.locator("#ir-mediacion")).to_be_visible()
        return None

    def profile_is_saved() -> str | None:
        page = ana()
        go_cuenta(c, page)
        open_section(page, "perfil")
        page.fill("#nombre-legal", "Ana 123")
        button(page, "Guardar mis datos").click()
        expect(page.locator('details[data-sec="perfil"] [role=alert]').first).to_contain_text(
            "Escribe tu nombre completo"
        )
        page.fill("#nombre-legal", "Ana María López Ruiz")
        page.fill("#telefono", "81 1234 5678")
        button(page, "Guardar mis datos").click()
        expect(page.locator("#toast")).to_contain_text("guardamos tus datos")
        page.reload()
        open_section(page, "perfil")
        expect(page.locator("#nombre-legal")).to_have_value("Ana María López Ruiz")
        expect(page.locator("#telefono")).to_have_value("8112345678")
        expect(page.locator("#telefono-estado")).to_contain_text("sin verificar")
        page.fill("#telefono", "123")
        button(page, "Guardar mis datos").click()
        expect(page.locator('details[data-sec="perfil"] [role=alert]').first).to_contain_text("10 números")
        return None

    def clabe_added_with_a_password() -> str | None:
        page = ana()
        go_cuenta(c, page)
        open_section(page, "perfil")
        expect(page.locator("#clabe-actual")).to_contain_text("Todavía no guardas")
        page.locator("#clabe-editar").click()
        page.fill("#clabe", CLABE)
        button(page, "Continuar").click()
        page.get_by_label("Tu contraseña de ahora").fill(PASSWORD)
        button(page, "Guardar CLABE").click()
        expect(page.locator("#toast")).to_contain_text("guardamos tu CLABE")
        open_section(page, "perfil")
        shown = page.locator("#clabe-actual")
        expect(shown).to_contain_text("BBVA México")
        expect(shown).to_contain_text(f"termina en {CLABE[-4:]}")
        if CLABE in page.content() or CLABE[:14] in page.content():
            return "the full CLABE is in the page"
        me = page.evaluate(
            """async () => (await fetch("/me", {headers: {"x-trato-session":
                JSON.parse(localStorage.getItem("tratoseguro:account")).session}})).text()"""
        )
        if CLABE in me or CLABE[:14] in me:
            return "GET /me returns more of the CLABE than its bank and last 4"
        return None

    def change_without_proof_is_refused() -> str | None:
        page = ana()
        go_cuenta(c, page)
        open_section(page, "perfil")
        page.locator("#clabe-editar").click()
        page.fill("#clabe", OTHER_CLABE)
        button(page, "Continuar").click()
        button(page, "Guardar CLABE").click()
        expect(page.locator('details[data-sec="perfil"] form [role=alert]').last).not_to_be_empty()
        page.get_by_label("Tu contraseña de ahora").fill("una-clave-equivocada-1")
        button(page, "Guardar CLABE").click()
        expect(page.locator('details[data-sec="perfil"] form [role=alert]').last).not_to_be_empty()
        page.reload()
        open_section(page, "perfil")
        expect(page.locator("#clabe-actual")).to_contain_text(f"termina en {CLABE[-4:]}")
        expect(page.locator("#clabe-actual")).not_to_contain_text("Santander")
        status, body = c.server.api("PUT", "/me/payout", {"clabe": OTHER_CLABE})
        if status == 200:
            return "the API accepted a payout CLABE with no session"
        return None if body.get("error") else "no error code from the API"

    def bad_clabe_says_what_to_do() -> str | None:
        page = ana()
        go_cuenta(c, page)
        open_section(page, "perfil")
        page.locator("#clabe-editar").click()
        page.fill("#clabe", "1234")
        button(page, "Continuar").click()
        page.get_by_label("Tu contraseña de ahora").fill(PASSWORD)
        button(page, "Guardar CLABE").click()
        expect(page.locator('details[data-sec="perfil"] form [role=alert]').last).to_contain_text("18 números")
        return None

    def clabe_removed() -> str | None:
        page = ana()
        go_cuenta(c, page)
        open_section(page, "perfil")
        page.locator("#clabe-quitar").click()
        page.get_by_label("Tu contraseña de ahora").fill(PASSWORD)
        button(page, "Quitar CLABE").last.click()
        expect(page.locator("#toast")).to_contain_text("quitamos tu CLABE")
        open_section(page, "perfil")
        expect(page.locator("#clabe-actual")).to_contain_text("Todavía no guardas")
        return None

    def privacy_page() -> str | None:
        version = c.server.get("/config.json")["privacyVersion"]
        _, page = phone(c)
        page.goto(c.server.base + "/#/privacidad")
        expect(page.get_by_role("heading", name="Aviso de privacidad")).to_be_visible()
        expect(page.locator("#privacidad-version")).to_contain_text(version)
        expect(page.locator("#privacidad-contacto")).to_contain_text(CONTACT)
        for text in ("Equipo TratoSeguro CoDi, proyecto académico", "ARCO", "dirección IP", "Hoy con nadie"):
            expect(page.get_by_text(text).first).to_be_visible()
        _, bare = phone(c)
        bare.goto(no_contact.base + "/#/privacidad")
        expect(bare.locator("#privacidad-version")).to_be_visible()
        if bare.locator("#privacidad-contacto").count() or bare.locator("a[href^=mailto]").count():
            return "the contact line shows although config.json has no contactEmail"
        return None

    def sign_up_needs_the_box() -> str | None:
        _, page = phone(c)
        email = "caja@ejemplo.test"
        fill_sign_up(c, page, "Caja", email)
        link = page.get_by_role("link", name="aviso de privacidad")
        expect(link).to_have_attribute("href", "#/privacidad")
        button(page, "Crear cuenta").click()
        expect(page.get_by_role("alert").filter(has_text="aviso de privacidad")).to_be_visible()
        expect(page.get_by_role("heading", name="Crear cuenta")).to_be_visible()
        if code_sent(c, email):
            return "an account was started without the checkbox"
        page.check("#acepto-privacidad")
        button(page, "Crear cuenta").click()
        confirm_email(c, page, email)
        leave_tour(page)
        go_cuenta(c, page)
        open_section(page, "perfil")
        expect(page.locator("#privacidad-estado")).to_contain_text("Aceptado el")
        if page.locator("#tarjeta-privacidad").count():
            return "the accept card shows after the sign-up recorded the acceptance"
        return None

    def existing_account_sees_the_card() -> str | None:
        page = account_without_notice(c, "Vieja", "vieja@ejemplo.test")
        go_cuenta(c, page)
        card = page.locator("#tarjeta-privacidad")
        expect(card).to_be_visible()
        expect(card.get_by_role("link", name="Leer el aviso")).to_have_attribute("href", "#/privacidad")
        c.shot(page, "card-privacidad")
        button(page, "Aceptar el aviso").click()
        expect(card).to_have_count(0)
        open_section(page, "perfil")
        expect(page.locator("#privacidad-estado")).to_contain_text("Aceptado el")
        page.reload()
        expect(page.locator("#reputacion-etiqueta")).to_be_visible()
        expect(page.locator("#tarjeta-privacidad")).to_have_count(0)
        return None

    def screenshots() -> str | None:
        for scheme in ("light", "dark"):
            _, page = phone(c, scheme)
            sign_up(c, page, "Ana Tema", f"{scheme}@ejemplo.test")
            create_deal(c, page, "Guitarra Yamaha", "3200")
            sign(page)
            _, seller = phone(c)
            guest(c, seller)
            deal_id, deal = create_deal(c, seller, "Bici de montaña rodada 29", "4300")
            sign(seller)
            page.goto(f"{c.server.base}/#deal={deal_id}&invite={deal['invite']}")
            sign(page)
            page.goto(c.server.base + "/#/")
            expect(page.get_by_role("heading", name="Te toca a ti")).to_be_visible()
            expect(page.locator(".trato-fila").first).to_be_visible()
            c.shot(page, f"1-inicio-{scheme}")
            go_cuenta(c, page)
            c.shot(page, f"2-cuenta-cerrada-{scheme}")
            open_section(page, "perfil")
            c.shot(page, f"3-cuenta-perfil-{scheme}")
            page.goto(c.server.base + "/#/privacidad")
            expect(page.get_by_role("heading", name="Aviso de privacidad")).to_be_visible()
            c.shot(page, f"4-privacidad-{scheme}")
        return None

    return {
        "the sections open and close; a person who is not a mediator has no Mediación": sections_open_and_close,
        "a mediator sees Mediación": mediators_see_mediacion,
        "legal name and phone are saved; a bad one says what to fix": profile_is_saved,
        "a CLABE added with a password shows only its bank and last 4": clabe_added_with_a_password,
        "a CLABE change without a proof is refused": change_without_proof_is_refused,
        "a malformed CLABE says what is wrong": bad_clabe_says_what_to_do,
        "removing the CLABE works": clabe_removed,
        "#/privacidad shows the version, and the contact only when set": privacy_page,
        "sign-up needs the checkbox and records the acceptance": sign_up_needs_the_box,
        "an existing account sees the accept card and can accept": existing_account_sees_the_card,
        "Inicio, Cuenta closed, Perfil open and the notice, light and dark (screenshots)": screenshots,
    }


def code_sent(c: Ctx, to: str) -> bool:
    return any(m["to"] == to for m in c.server.get("/dev/mail")["mail"])


def main() -> int:
    plain = Server()
    try:
        with session(Server(extra_env={"CONTACT_EMAIL": CONTACT})) as c:
            return run(checks(c, plain), c)
    finally:
        plain.stop()


if __name__ == "__main__":
    sys.exit(main())
