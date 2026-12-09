#!/usr/bin/env python3
# ruff: noqa: T201  -- a command-line tool: its output is the report
"""Drives the TratoSeguro CoDi phone app the way a person does, on the real web/ code and the real API handler.

    python3 .claude/skills/verify/drive.py doctor
    python3 .claude/skills/verify/drive.py <journey>|all --out <dir> [--port N] [--headed]

It starts its own dev server (moto DynamoDB + FakePey, see backend/tests/dev_server.py) on a free port, drives
Chromium at 390x844, saves screenshots and ARIA snapshots under <dir>/<journey>/, and stops the server it started.
Exit 0 only when every requested journey passes. A JS page error fails the journey. No AWS, no pey, no real money.
Needs the repo's .venv (`pnpm py:setup`: it pins Playwright and installs Chromium). Under a Python without
Playwright the script re-runs itself with .venv/bin/python.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VIEWPORT = {"width": 390, "height": 844}
WAIT = 15_000  # ms an expectation may take; the app polls the API every 3 s
PHOTO_JS = """() => { const c = document.createElement('canvas'); c.width = 320; c.height = 240;
  const g = c.getContext('2d'); g.fillStyle = 'hsl(' + (Math.random() * 360) + ',60%,50%)'; g.fillRect(0, 0, 320, 240);
  g.fillStyle = '#fff'; g.font = '32px sans-serif'; g.fillText('verify ' + Date.now(), 20, 120);
  return c.toDataURL('image/jpeg', 0.9).split(',')[1]; }"""

PLAYWRIGHT_HELP = (
    "Playwright for Python is not installed for this interpreter.\n"
    "  Fix: pnpm py:setup   (installs Playwright and Chromium into .venv; drive.py then re-runs itself under .venv)"
)
CHROMIUM_HELP = (
    "Chromium could not start for Playwright.\n"
    "  Fix: pnpm py:setup, or .venv/bin/python -m playwright install chromium\n"
    "  (set PLAYWRIGHT_BROWSERS_PATH if browsers live elsewhere)\n"
    "  On a bare Linux VM also run: python3 -m playwright install-deps chromium"
)

try:
    from playwright.sync_api import Browser, BrowserContext, Page, expect, sync_playwright
except ImportError:
    for _rel in (".venv/bin/python", ".venv/Scripts/python.exe"):
        _venv = ROOT / _rel
        if _venv.exists() and Path(sys.executable).resolve() != _venv.resolve() and not os.environ.get("DRIVE_REEXEC"):
            os.environ["DRIVE_REEXEC"] = "1"
            sys.exit(subprocess.call([str(_venv), *sys.argv]))  # noqa: S603
    print(PLAYWRIGHT_HELP, file=sys.stderr)
    sys.exit(2)


# ---------------------------------------------------------------- the server this run owns


def venv_python() -> Path:
    for rel in (".venv/bin/python", ".venv/Scripts/python.exe"):
        if (ROOT / rel).exists():
            return ROOT / rel
    print(
        f"{ROOT}/.venv is missing, so the dev server cannot start.\n"
        "  Fix: pnpm install --frozen-lockfile && pnpm py:setup",
        file=sys.stderr,
    )
    sys.exit(2)


class DevServer:
    """`backend/tests/dev_server.py` on a free port. Fresh moto tables, so every run starts from an empty app."""

    def __init__(self, log_path: Path) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base = f"http://localhost:{self.port}"  # passkeys refuse 127.0.0.1
        env = {**os.environ, "PORT": str(self.port), "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT / "backend")}
        self.log = log_path.open("w", encoding="utf-8")
        self.proc = subprocess.Popen(  # noqa: S603
            [str(venv_python()), str(ROOT / "backend/tests/dev_server.py")],
            cwd=ROOT,
            env=env,
            stdout=self.log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def wait_ready(self) -> None:
        deadline = time.time() + 60
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise SystemExit(f"dev server exited with {self.proc.returncode}; see {self.log.name}")
            try:
                if self.get_json("/config.json").get("dev") is True:
                    self.get_json("/dev/mail")  # the mail box answers: the handler, moto and FakePey are wired
                    return
            except OSError:
                time.sleep(0.3)
        raise SystemExit(f"dev server not ready after 60 s; see {self.log.name}")

    def get_json(self, path: str) -> dict:
        with urllib.request.urlopen(self.base + path, timeout=5) as r:  # noqa: S310
            return json.loads(r.read())

    def mail_code(self, to: str) -> str:
        """The 6-digit code the app mailed to `to` (the dev server lists the last 10 mails at /dev/mail)."""
        mails = [m for m in self.get_json("/dev/mail")["mail"] if m["to"] == to]
        assert mails, f"no mail to {to} at /dev/mail"
        return mails[-1]["code"]

    def mail_link(self, to: str, subject: str) -> str:
        """The one-use token in the latest mail to `to` whose subject has `subject` (link mails keep it in `code`)."""
        mails = [m for m in self.get_json("/dev/mail")["mail"] if m["to"] == to and subject in m["subject"]]
        assert mails, f"no mail to {to} with subject {subject!r} at /dev/mail"
        return mails[-1]["code"]

    def stop(self) -> None:
        if self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)  # the group we started, never a process name
                self.proc.wait(timeout=10)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                os.killpg(self.proc.pid, signal.SIGKILL)
        self.log.close()


# ---------------------------------------------------------------- journey plumbing


class Failed(Exception):
    pass


class Run:
    """One journey: numbered screenshots + ARIA snapshots, named steps, JS page errors, a verdict."""

    def __init__(self, name: str, out: Path, browser: Browser, server: DevServer) -> None:
        self.name, self.dir, self.browser, self.server = name, out / name, browser, server
        self.dir.mkdir(parents=True, exist_ok=True)
        self.steps: list[dict[str, str]] = []
        self.js_errors: list[str] = []
        self.n = 0

    def phone(self, label: str = "", *, scheme: str = "light", passkey: bool = False) -> Page:
        ctx: BrowserContext = self.browser.new_context(
            viewport=VIEWPORT,
            device_scale_factor=2,
            is_mobile=True,
            has_touch=True,
            color_scheme=scheme,
            locale="es-MX",
        )
        ctx.set_default_timeout(WAIT)
        expect.set_options(timeout=WAIT)
        page = ctx.new_page()
        page.on("pageerror", lambda e: self.js_errors.append(f"{label or 'phone'}: {e}"))
        if passkey:  # a virtual fingerprint reader: the real WebAuthn calls run against it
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
        return page

    def shot(self, page: Page, tag: str) -> None:
        self.n += 1
        stem = self.dir / f"{self.n:02d}-{tag}"
        page.screenshot(path=f"{stem}.png")
        Path(f"{stem}.aria.txt").write_text(page.locator("body").aria_snapshot(), encoding="utf-8")

    def step(self, what: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:
            self.steps.append(
                {"step": what, "result": "FAIL", "why": " ".join(str(e).split())[:300] or type(e).__name__}
            )
            raise Failed(what) from e
        self.steps.append({"step": what, "result": "ok"})

    def finish(self, failed: Failed | None, pages: list[Page]) -> bool:
        if failed is not None:
            for i, p in enumerate(pages):
                with contextlib.suppress(Exception):  # the page may be gone; the step list still tells the story
                    p.screenshot(path=str(self.dir / f"FAIL-{i}.png"))
        ok = failed is None and not self.js_errors
        verdict = {"journey": self.name, "ok": ok, "steps": self.steps, "js_errors": self.js_errors}
        (self.dir / "result.json").write_text(json.dumps(verdict, ensure_ascii=False, indent=2), encoding="utf-8")
        for s in self.steps:
            print(f"  {s['result']:<4} {s['step']}" + (f"  -> {s['why']}" if s["result"] == "FAIL" else ""))
        for e in self.js_errors:
            print(f"  FAIL JS page error: {e}")
        print(f"{'PASS' if ok else 'FAIL'} {self.name}  (evidence: {self.dir})")
        return ok


def btn(page: Page, name: str, *, exact: bool = True):
    return page.get_by_role("button", name=name, exact=exact)


def text(page: Page, pattern: str):
    return page.get_by_text(re.compile(pattern))


def open_section(page: Page, key: str) -> None:
    """Cuenta is a list of closed sections (perfil, seguridad, tratos, avisos, mediacion, ayuda): open one to use it."""
    section = page.locator(f'details[data-sec="{key}"]')
    expect(section).to_be_visible()
    if section.get_attribute("open") is None:
        section.locator(":scope > summary").click()
    expect(section).to_have_attribute("open", "")


def leave_tour(page: Page) -> None:
    """A new account starts in the tour: skip it and ask never to see it again, so the journey reaches Inicio."""
    btn(page, "Saltar").click()
    btn(page, "No volver a repetir").click()


def sign_up_passkey(page: Page, base: str, name: str) -> None:
    page.goto(base)
    btn(page, "Crear cuenta").click()
    page.fill("#nombre", name)
    page.check("#acepto-privacidad")
    btn(page, "Crear con huella o cara").click()
    leave_tour(page)
    expect(page.get_by_role("heading", name=f"Hola, {name}")).to_be_visible()


def sign_up_email(run: Run, page: Page, name: str, email: str, password: str = "una-clave-larga-42") -> None:  # noqa: S107
    page.goto(run.server.base)
    btn(page, "Crear cuenta").click()
    page.fill("#nombre", name)
    page.fill("#correo", email)
    page.fill("#clave", password)
    page.check("#acepto-privacidad")
    btn(page, "Crear cuenta").click()
    expect(page.get_by_role("heading", name="Revisa tu correo")).to_be_visible()
    code = run.server.mail_code(email)
    boxes = page.locator("input[inputmode=numeric]")
    for i, digit in enumerate(code):
        boxes.nth(i).fill(digit)
    btn(page, "Confirmar correo").click()
    leave_tour(page)
    expect(page.get_by_role("heading", name=f"Hola, {name}")).to_be_visible()


def submit_deal(page: Page) -> str:
    btn(page, "Crear trato").click()
    expect(page.get_by_role("heading", name="Invita a quien compra")).to_be_visible()
    invite = page.locator(".tarjeta-tinta p.mono").inner_text().strip()
    assert "#deal=" in invite and "&invite=" in invite, f"invite link not shown: {invite!r}"
    return invite


def sign_contract(page: Page, *, last: bool = False, name: str = "Ana Pérez") -> None:
    """Tick the read box, type the name and sign. The first signer waits for the other; the last moves on to paying."""
    page.check("#acepto")
    page.fill("#firma-nombre", name)
    btn(page, "Firmar trato").click()
    if not last:
        expect(page.get_by_text("Ya firmaste")).to_be_visible()


def new_deal(page: Page, title: str, amount: str) -> str:
    """Nuevo trato form, filled and sent. Returns the invite link the seller sees."""
    page.goto(page.url.split("#")[0] + "#/nuevo/general")
    page.fill("#titulo", title)
    page.fill("#monto", amount)
    return submit_deal(page)


def sign_out(page: Page) -> None:
    page.goto(page.url.split("#")[0] + "#/cuenta")
    btn(page, "Cerrar sesión").click()
    expect(page.get_by_role("button", name="Iniciar sesión")).to_be_visible()


# ---------------------------------------------------------------- journeys


def passkey(run: Run) -> bool:
    """Passkey sign-up, create a deal, sign out, sign in on a new phone, Historial, buyer opens the invite."""
    base, failed, pages = run.server.base, None, []
    try:
        page = run.phone("seller", passkey=True)
        pages.append(page)
        run.step("passkey sign-up lands on Inicio", lambda: sign_up_passkey(page, base, "Ana Passkey"))
        run.shot(page, "inicio-vacio")
        invite: list[str] = []
        run.step(
            "seller creates a deal and sees the invite link",
            lambda: invite.append(new_deal(page, "Bici de montaña", "1500")),
        )
        run.shot(page, "trato-creado")
        run.step(
            "Inicio lists the deal under Te toca a ti",
            lambda: (page.goto(base + "/#/"), expect(page.get_by_text("Bici de montaña")).to_be_visible()),
        )
        run.step("sign out returns to Bienvenida", lambda: sign_out(page))
        run.shot(page, "tras-cerrar-sesion")

        def new_phone() -> None:  # no local tokens at all; only the passkey remembers the account
            page.evaluate("localStorage.clear()")
            page.goto(base)
            btn(page, "Iniciar sesión").click()
            btn(page, "Entrar con huella o cara").click()
            expect(page.get_by_role("heading", name="Hola, Ana Passkey")).to_be_visible()

        run.step("sign in on a new phone with the passkey", new_phone)
        run.step(
            "Historial shows the deal",
            lambda: (
                page.goto(base + "/#/historial"),
                expect(page.get_by_role("article").get_by_text("Bici de montaña")).to_be_visible(),
            ),
        )
        run.shot(page, "historial")
        buyer = run.phone("buyer")
        pages.append(buyer)

        def buyer_opens() -> None:
            buyer.goto(invite[0])
            expect(buyer.get_by_role("heading", name="Bici de montaña")).to_be_visible()
            expect(buyer.get_by_role("heading", name="El contrato completo")).to_be_visible()
            expect(btn(buyer, "Firmar trato")).to_be_visible()

        run.step("buyer opens the invite without an account and sees the contract", buyer_opens)
        run.shot(buyer, "comprador-contrato")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def email(run: Run) -> bool:
    """Email sign-up with the code from /dev/mail, sign out, wrong password is refused, right password enters."""
    base, failed, pages = run.server.base, None, []
    try:
        page = run.phone("email")
        pages.append(page)
        run.step(
            "sign-up asks for the mailed code",
            lambda: (
                page.goto(base),
                btn(page, "Crear cuenta").click(),
                page.fill("#nombre", "Ana Correo"),
                page.fill("#correo", "ana@ejemplo.test"),
                page.fill("#clave", "una-clave-larga-42"),
                page.check("#acepto-privacidad"),
                btn(page, "Crear cuenta").click(),
                expect(page.get_by_role("heading", name="Revisa tu correo")).to_be_visible(),
            ),
        )
        run.shot(page, "revisa-correo")

        def confirm() -> None:
            boxes = page.locator("input[inputmode=numeric]")
            for i, digit in enumerate(run.server.mail_code("ana@ejemplo.test")):
                boxes.nth(i).fill(digit)
            btn(page, "Confirmar correo").click()
            leave_tour(page)
            expect(page.get_by_role("heading", name="Hola, Ana Correo")).to_be_visible()

        run.step("the mailed code confirms the email and enters", confirm)
        run.shot(page, "adentro")
        run.step("sign out", lambda: sign_out(page))

        def wrong_password() -> None:
            page.evaluate("localStorage.clear()")
            page.goto(base)
            btn(page, "Iniciar sesión").click()
            page.fill("#correo", "ana@ejemplo.test")
            page.fill("#clave", "mal-clave-12345")
            btn(page, "Entrar").click()
            expect(page.locator("p.error[role=alert]")).not_to_be_empty()
            expect(page.get_by_role("heading", name="Entrar")).to_be_visible()

        run.step("a wrong password is refused with a message", wrong_password)
        run.shot(page, "clave-mala")

        def right_password() -> None:
            page.fill("#clave", "una-clave-larga-42")
            btn(page, "Entrar").click()
            expect(page.get_by_role("heading", name="Hola, Ana Correo")).to_be_visible()

        run.step("the right password enters", right_password)
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def hide(run: Run) -> bool:
    """Hide a deal from Historial (with confirmation), see it leave Inicio, show it again from Ver tratos ocultos."""
    base, failed, pages = run.server.base, None, []
    try:
        page = run.phone("hide", passkey=True)
        pages.append(page)
        run.step(
            "sign up and create a deal",
            lambda: (sign_up_passkey(page, base, "Ana Oculta"), new_deal(page, "Bici de montaña", "1500")),
        )

        def hide_it() -> None:
            page.goto(base + "/#/historial")
            card = page.get_by_role("article").filter(has_text="Bici de montaña")
            expect(card).to_be_visible()
            btn(page, "Ocultar").first.click()
            expect(page.get_by_text("El trato se queda guardado")).to_be_visible()  # the confirmation
            run.shot(page, "confirma-ocultar")
            btn(page, "Sí, ocultar").click()
            expect(page.get_by_role("article").filter(has_text="Bici de montaña")).to_have_count(0)

        run.step("Ocultar asks to confirm, then the deal leaves Historial", hide_it)
        run.shot(page, "historial-sin-trato")
        run.step(
            "the deal is gone from Inicio too",
            lambda: (
                page.goto(base + "/#/"),
                expect(page.get_by_role("heading", name="Hola, Ana Oculta")).to_be_visible(),
                expect(page.get_by_text("Bici de montaña")).to_have_count(0),
            ),
        )

        def unhide() -> None:
            page.goto(base + "/#/historial")
            btn(page, "Ver tratos ocultos").click()
            expect(page.get_by_text("Bici de montaña")).to_be_visible()
            run.shot(page, "tratos-ocultos")
            btn(page, "Mostrar de nuevo").click()
            expect(page.get_by_role("article").filter(has_text="Bici de montaña")).to_be_visible()

        run.step("Ver tratos ocultos lists it and Mostrar de nuevo brings it back", unhide)
        run.shot(page, "historial-de-vuelta")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def photos(run: Run) -> bool:
    """Create a deal with two photos through #fotos; seller and buyer both see 'Fotos selladas: 2'."""
    base, failed, pages = run.server.base, None, []
    try:
        page = run.phone("seller")
        pages.append(page)
        page.goto(base)
        run.step(
            "continue without an account",
            lambda: (
                page.get_by_role("button", name="Seguir sin cuenta").click(),
                page.goto(base + "/#/nuevo/general"),
            ),
        )
        import base64

        shots = [
            {"name": f"foto{i}.jpg", "mimeType": "image/jpeg", "buffer": base64.b64decode(page.evaluate(PHOTO_JS))}
            for i in (1, 2)
        ]

        def attach() -> None:
            page.fill("#titulo", "Guitarra eléctrica")
            page.fill("#monto", "2500")
            page.set_input_files("#fotos", shots)
            expect(page.locator("#fotos").locator("xpath=..").locator("img")).to_have_count(2)

        run.step("two photos are attached and shown as thumbnails", attach)
        run.shot(page, "crear-con-fotos")
        invite: list[str] = []
        run.step(
            "seller creates the deal and sees 'Fotos selladas: 2'",
            lambda: (
                invite.append(submit_deal(page)),
                expect(page.locator("#sellos")).to_contain_text("Fotos selladas: 2"),
            ),
        )
        run.shot(page, "vendedor-sellos")
        buyer = run.phone("buyer")
        pages.append(buyer)

        def buyer_sees() -> None:
            buyer.goto(invite[0])
            expect(buyer.locator("#sellos")).to_contain_text("Fotos selladas: 2")
            expect(buyer.get_by_role("button", name=re.compile(r"^Ver foto \d de 2$"))).to_have_count(2)

        run.step("buyer sees 'Fotos selladas: 2' and both photos", buyer_sees)
        run.shot(buyer, "comprador-fotos")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def contract(run: Run) -> bool:
    """An electronics deal made from the guided form: both parties sign with their names and the receipt shows
    the contract's version, its hash and both names."""
    base, failed, pages = run.server.base, None, []
    try:
        seller = run.phone("seller")
        pages.append(seller)
        run.step(
            "the four cards open the guided form",
            lambda: (
                seller.goto(base),
                btn(seller, "Seguir sin cuenta").click(),
                seller.goto(base + "/#/nuevo"),
                expect(seller.locator("a.elige")).to_have_count(4),
                seller.locator("a.elige", has_text="Electrónica").click(),
                expect(seller.locator("#f-imei_or_serial")).to_be_visible(),
            ),
        )
        run.shot(seller, "formulario-electronica")

        def fill_and_create() -> None:
            seller.fill("#f-brand", "Apple")
            seller.fill("#f-model", "iPhone 13")
            seller.fill("#f-imei_or_serial", "490154203237517")
            seller.select_option("#f-condition", "GOOD")
            seller.fill("#monto", "7000")
            btn(seller, "Crear trato").click()
            expect(seller.locator("#e-imei_or_serial")).to_contain_text("IMEI no es válido")
            seller.fill("#f-imei_or_serial", "490154203237518")

        run.step("a bad IMEI is refused with its own line and keeps the form", fill_and_create)
        invite: list[str] = []
        run.step("fixed, the deal is created", lambda: invite.append(submit_deal(seller)))
        run.step(
            "the sign screen leads with the summary, then the full contract",
            lambda: (
                expect(seller.get_by_role("heading", name="En pocas palabras")).to_be_visible(),
                expect(seller.get_by_role("heading", name="El contrato completo")).to_be_visible(),
            ),
        )
        run.shot(seller, "firma-contrato")
        run.step("seller signs with a name", lambda: sign_contract(seller, name="Vera Vende"))
        buyer = run.phone("buyer")
        pages.append(buyer)
        run.step(
            "buyer opens the invite and signs with a name",
            lambda: (
                buyer.goto(invite[0]),
                expect(btn(buyer, "Firmar trato")).to_be_visible(),
                sign_contract(buyer, last=True, name="Luis Compra"),
            ),
        )
        run.step(
            "buyer pays, checks the item and shows the pass",
            lambda: (
                buyer.get_by_role("button", name=re.compile("Simular pago")).click(),
                expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible(),
                [buyer.check(f"#c{i}") for i in range(3)],
                btn(buyer, "Ya lo tengo, mostrar QR").click(),
                expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible(),
                seller.fill("#pase", (buyer.locator("details p.mono").text_content() or "").strip()),
                btn(seller, "Confirmar con el código").click(),
                expect(seller.get_by_role("heading", name=re.compile("Recibes"))).to_be_visible(),
            ),
        )

        def receipt_shows_contract(who: str, page: Page) -> None:
            page.reload()
            page.get_by_role("link", name="Ver comprobante").click()
            expect(page.get_by_text("Contrato de Electrónica, versión 1", exact=True)).to_be_visible()
            expect(page.locator("#huella")).to_have_text(re.compile(r"^[0-9a-f]{64}$"))
            expect(page.get_by_text("como «Vera Vende»")).to_be_visible()
            expect(page.get_by_text("como «Luis Compra»")).to_be_visible()
            run.shot(page, f"comprobante-contrato-{who}")

        run.step(
            "the seller's receipt shows version, hash and both names",
            lambda: receipt_shows_contract("vendedor", seller),
        )
        run.step(
            "the buyer's receipt shows version, hash and both names", lambda: receipt_shows_contract("comprador", buyer)
        )
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def theme(run: Run) -> bool:
    """Cuenta > Ayuda opens in dark and in light; the two schemes paint different backgrounds."""
    failed, pages, backgrounds = None, [], {}
    try:
        for scheme in ("dark", "light"):
            page = run.phone(scheme, scheme=scheme)
            pages.append(page)
            run.step(
                f"{scheme}: sign up by email",
                lambda p=page, s=scheme: sign_up_email(run, p, "Ana Tema", f"{s}@ejemplo.test"),
            )

            def help_open(p: Page = page, s: str = scheme) -> None:
                p.goto(run.server.base + "/#/cuenta")
                open_section(p, "ayuda")
                expect(p.get_by_role("heading", name="Cómo funciona")).to_be_visible()
                p.get_by_text("¿Y si cambio de teléfono?").click()
                expect(p.get_by_text("Entra con “Iniciar sesión”")).to_be_visible()
                backgrounds[s] = p.evaluate("getComputedStyle(document.body).backgroundColor")

            run.step(f"{scheme}: Ayuda answers open", help_open)
            run.shot(page, f"ayuda-{scheme}")
        run.step(
            "dark and light paint different backgrounds",
            lambda: _assert(backgrounds["dark"] != backgrounds["light"], f"same background {backgrounds}"),
        )
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def pay_release(run: Run) -> bool:
    """Seller (email) and buyer (no account) sign; buyer pays with Simular pago, passes the QR code; money releases."""
    base, failed, pages = run.server.base, None, []
    try:
        seller = run.phone("seller")
        pages.append(seller)
        run.step("seller signs up by email", lambda: sign_up_email(run, seller, "Vera Vende", "vera@ejemplo.test"))
        invite: list[str] = []
        run.step(
            "seller creates a 1500 deal and signs",
            lambda: (invite.append(new_deal(seller, "Bici de montaña", "1500")), sign_contract(seller)),
        )
        run.shot(seller, "vendedor-firmo")
        buyer = run.phone("buyer")
        pages.append(buyer)
        run.step(
            "buyer opens the invite and signs",
            lambda: (
                buyer.goto(invite[0]),
                expect(btn(buyer, "Firmar trato")).to_be_visible(),
                sign_contract(buyer, last=True),
            ),
        )

        def pay_screen() -> None:
            expect(buyer.get_by_role("heading", name="Paga con CoDi")).to_be_visible()
            expect(buyer.get_by_label("Código QR de cobro CoDi")).to_be_visible()
            expect(buyer.get_by_text(re.compile(r"\$1,500")).first).to_be_visible()
            expect(seller.get_by_role("heading", name="Los dos firmaron")).to_be_visible()

        run.step("both signed: buyer sees the CoDi QR and the amount; seller waits", pay_screen)
        run.shot(buyer, "comprador-paga")
        run.shot(seller, "vendedor-espera")
        run.step(
            "Simular pago funds the deal (buyer: money guarded, seller: deliver)",
            lambda: (
                buyer.get_by_role("button", name=re.compile("Simular pago")).click(),
                expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible(),
                expect(seller.get_by_text("El dinero ya está guardado.")).to_be_visible(),
            ),
        )
        run.shot(buyer, "comprador-guardado")
        run.shot(seller, "vendedor-entrega")

        def buyer_issues_pass() -> str:
            btn(buyer, "Ya lo tengo, mostrar QR").click()
            expect(buyer.get_by_text("Revisa los tres puntos")).to_be_visible()  # refused until the checks are ticked
            for i in range(3):
                buyer.check(f"#c{i}")
            btn(buyer, "Ya lo tengo, mostrar QR").click()
            expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
            code = buyer.locator("details p.mono").text_content() or ""
            assert code.strip(), "the handover pass code is empty"
            return code.strip()

        code: list[str] = []
        run.step("buyer must tick the 3 checks, then shows the one-use pass", lambda: code.append(buyer_issues_pass()))
        run.shot(buyer, "comprador-pase")

        def seller_scans() -> None:
            seller.fill("#pase", code[0])
            btn(seller, "Confirmar con el código").click()
            expect(seller.get_by_role("heading", name=re.compile(r"Trato\s+hecho"))).to_be_visible()
            expect(seller.get_by_role("heading", name=re.compile(r"Recibes \$1,500"))).to_be_visible()
            expect(buyer.get_by_role("heading", name=re.compile(r"Quien vende recibió \$1,500"))).to_be_visible()

        run.step("seller enters the pass: seller is paid $1,500, buyer sees it settled", seller_scans)
        run.shot(seller, "vendedor-trato-hecho")
        run.shot(buyer, "comprador-trato-hecho")

        def second_view() -> None:  # the stored result, read through a different screen
            seller.goto(base + "/#/historial")
            run_filter = seller.get_by_role("button", name="Cerrados")
            run_filter.click()
            card = seller.get_by_role("article").filter(has_text="Bici de montaña")
            expect(card.get_by_text("Recibiste tu dinero.")).to_be_visible()
            card.get_by_text(re.compile(r"Movimientos \(\d+\)")).click()
            expect(card.get_by_text("Liberado a quien vende")).to_be_visible()
            seller.goto(base + "/#/cuenta")
            open_section(seller, "tratos")
            expect(seller.locator("#reputacion")).to_have_text("1")

        run.step("Historial says 'Recibiste tu dinero.', lists the release, reputation is 1", second_view)
        run.shot(seller, "vendedor-historial")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def recovery(run: Run) -> bool:
    """Forgot password: mailed link, token leaves the address bar, new password signs in, link works once."""
    base, failed, pages = run.server.base, None, []
    mail, first, second = "rita@ejemplo.test", "una-clave-larga-42", "otra-clave-larga-77"
    try:
        page = run.phone("recovery")
        pages.append(page)
        run.step("sign up by email", lambda: sign_up_email(run, page, "Rita Recupera", mail, first))
        run.step("sign out", lambda: sign_out(page))

        def ask_link() -> None:
            page.evaluate("localStorage.clear()")
            page.goto(base)
            btn(page, "Iniciar sesión").click()
            page.fill("#correo", mail)
            page.get_by_role("button", name="¿Olvidaste tu contraseña?").click()
            expect(page.get_by_role("heading", name="Nueva contraseña")).to_be_visible()
            btn(page, "Mandar enlace").click()
            expect(page.get_by_role("heading", name="Revisa tu correo")).to_be_visible()
            expect(page.get_by_text("Vale 1 hora")).to_be_visible()

        run.step("'¿Olvidaste tu contraseña?' mails a link and says to check the mail", ask_link)
        run.shot(page, "revisa-enlace")
        token: list[str] = []

        def open_link() -> None:
            token.append(run.server.mail_link(mail, "Cambia tu contraseña"))
            page.goto(f"{base}/#/restablecer/{token[0]}")
            expect(page.get_by_role("heading", name="Elige tu contraseña nueva")).to_be_visible()
            _assert(token[0] not in page.url, "the token is still in the address bar")
            _assert(page.url.endswith("#/restablecer"), f"unexpected address {page.url}")

        run.step("the link opens 'Elige tu contraseña nueva' and the token leaves the address bar", open_link)
        run.shot(page, "elige-clave")

        def reset() -> None:
            page.fill("#clave", second)
            btn(page, "Cambiar contraseña").click()
            expect(page.locator("#reputacion-etiqueta")).to_be_visible()
            expect(btn(page, "Cerrar sesión")).to_be_visible()

        run.step("a new password lands signed in on Cuenta", reset)
        run.shot(page, "dentro")

        def reuse() -> None:
            page.goto(f"{base}/#/restablecer/{token[0]}")
            expect(page.get_by_role("heading", name="Elige tu contraseña nueva")).to_be_visible()
            page.fill("#clave", "tercera-clave-larga-99")
            btn(page, "Cambiar contraseña").click()
            expect(page.locator("p.error[role=alert]")).not_to_be_empty()
            expect(btn(page, "Pedir otro enlace")).to_be_visible()

        run.step("the same link again is refused with 'Pedir otro enlace'", reuse)
        run.shot(page, "enlace-usado")
        run.step(
            "'Pedir otro enlace' leads back to asking for a link",
            lambda: (
                btn(page, "Pedir otro enlace").click(),
                expect(page.get_by_role("heading", name="Nueva contraseña")).to_be_visible(),
            ),
        )

        def new_password_works() -> None:
            sign_out_url = page.url.split("#")[0]
            page.evaluate("localStorage.clear()")
            page.goto(sign_out_url + "#/bienvenida")
            page.reload()
            btn(page, "Iniciar sesión").click()
            page.fill("#correo", mail)
            page.fill("#clave", second)
            btn(page, "Entrar").click()
            expect(page.get_by_role("heading", name="Hola, Rita Recupera")).to_be_visible()

        run.step("the new password signs in on a fresh phone", new_password_works)
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def proof(run: Run) -> bool:
    """Adding a passkey asks for the password: wrong is refused in Spanish, right adds it; removing it asks again."""
    base, failed, pages = run.server.base, None, []
    password = "una-clave-larga-42"  # noqa: S105
    try:
        page = run.phone("proof", passkey=True)
        pages.append(page)
        run.step("sign up by email", lambda: sign_up_email(run, page, "Pablo Prueba", "pablo@ejemplo.test", password))

        def open_proof() -> None:
            page.goto(base + "/#/cuenta")
            open_section(page, "seguridad")
            btn(page, "Agregar este teléfono").click()
            expect(page.get_by_text("confirma que eres tú")).to_be_visible()
            expect(page.get_by_label("Tu contraseña de ahora")).to_be_visible()

        run.step("Cuenta > 'Agregar este teléfono' asks for the current password", open_proof)
        run.shot(page, "pide-clave")

        def wrong() -> None:
            page.get_by_label("Tu contraseña de ahora").fill("mal-clave-12345")
            btn(page, "Agregar este teléfono").click()
            expect(page.locator('details[data-sec="seguridad"] p.error[role=alert]')).to_contain_text(
                "No pudimos confirmar que eres tú"
            )
            expect(page.get_by_label("Tu contraseña de ahora")).to_be_visible()
            expect(btn(page, "Agregar este teléfono")).to_be_enabled()
            _assert(page.get_by_text("Acceso 1").count() == 0, "a wrong proof added a passkey")

        run.step("a wrong password shows an error and keeps the field to try again", wrong)
        run.shot(page, "clave-mala")

        def right() -> None:
            page.get_by_label("Tu contraseña de ahora").fill(password)
            btn(page, "Agregar este teléfono").click()
            expect(page.get_by_text("Acceso 1")).to_be_visible()
            expect(page.get_by_text("Este teléfono ya puede entrar a tu cuenta")).to_be_visible()

        run.step("the right password adds the passkey: 'Acceso 1' is listed", right)
        run.shot(page, "huella-agregada")

        def remove() -> None:
            btn(page, "Quitar").click()
            expect(page.get_by_label("Tu contraseña de ahora")).to_be_visible()
            run.shot(page, "quitar-pide-clave")
            page.get_by_label("Tu contraseña de ahora").fill(password)
            page.locator("form").get_by_role("button", name="Quitar", exact=True).click()
            expect(page.get_by_text("Acceso 1")).to_have_count(0)

        run.step("'Quitar' asks for the password and removes the passkey", remove)

        def asked_again() -> None:
            btn(page, "Agregar este teléfono").click()
            expect(page.get_by_label("Tu contraseña de ahora")).to_be_visible()

        run.step("adding again asks for the proof again", asked_again)
        run.shot(page, "pide-clave-otra-vez")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def email_change(run: Run) -> bool:
    """Change the email: proof, link to the current mailbox, code to the new address, Cuenta shows the new one."""
    base, failed, pages = run.server.base, None, []
    MASK = {"olga@ejemplo.test": "ol***@ejemplo.test", "marta@ejemplo.test": "ma***@ejemplo.test"}
    old, new, password = "olga@ejemplo.test", "marta@ejemplo.test", "una-clave-larga-42"
    try:
        page = run.phone("email-change")
        pages.append(page)
        run.step("sign up by email", lambda: sign_up_email(run, page, "Olga Cambia", old, password))

        def request_change() -> None:
            page.goto(base + "/#/cuenta")
            open_section(page, "seguridad")
            expect(page.get_by_text(MASK[old], exact=True)).to_be_visible()  # Cuenta masks the address
            btn(page, "Cambiar correo").click()
            page.fill("#correo", new)
            page.fill("#clave", "clave-nueva-larga-55")
            btn(page, "Cambiar correo").click()
            page.get_by_label("Tu contraseña de ahora").fill(password)
            page.locator("form").get_by_role("button", name="Cambiar correo", exact=True).last.click()
            expect(page.get_by_text("Revisa tu correo de ahora")).to_be_visible()
            expect(page.get_by_text(f"Te mandamos un enlace a {MASK[old]}")).to_be_visible()

        run.step("change asks for the password, then says to confirm from the current mailbox", request_change)
        run.shot(page, "confirma-desde-correo-actual")

        def open_link() -> None:
            token = run.server.mail_link(old, "Confirma el cambio de correo")
            page.goto(f"{base}/#/correo/{token}")
            expect(page.get_by_role("heading", name="Confirma tu correo")).to_be_visible()
            _assert(token not in page.url, "the token is still in the address bar")
            btn(page, "Confirmar cambio").click()
            expect(page.get_by_role("heading", name="Revisa tu correo")).to_be_visible()
            expect(page.get_by_text(new).first).to_be_visible()

        run.step("the link from the current mailbox asks for the code sent to the new address", open_link)
        run.shot(page, "codigo-correo-nuevo")

        def confirm_code() -> None:
            boxes = page.locator("input[inputmode=numeric]")
            for i, digit in enumerate(run.server.mail_code(new)):
                boxes.nth(i).fill(digit)
            btn(page, "Confirmar correo").click()
            expect(page.locator("#reputacion-etiqueta")).to_be_visible()

        run.step("the code from the new address confirms and returns to Cuenta", confirm_code)

        def shows_new() -> None:
            expect(page.get_by_text(MASK[new], exact=True)).to_be_visible()
            expect(page.get_by_text(MASK[old], exact=True)).to_have_count(0)

        run.step("Cuenta shows the new address and no longer the old one", shows_new)
        run.shot(page, "cuenta-correo-nuevo")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def continue_as_guest(page: Page, base: str) -> None:
    page.goto(base)
    btn(page, "Seguir sin cuenta").click()
    expect(page.locator("#tabs")).to_be_visible()


def deal_id_of(invite: str) -> str:
    found = re.search(r"deal=([0-9a-f]{32})", invite)
    assert found, f"no deal id in {invite!r}"
    return found.group(1)


def cancel(run: Run) -> bool:
    """Seller cancels a fresh deal and the invite shows it cancelled; then a buyer joins (signs) and declines."""
    base, failed, pages = run.server.base, None, []
    try:
        seller = run.phone("seller")
        pages.append(seller)
        run.step("seller continues as guest", lambda: continue_as_guest(seller, base))
        invite: list[str] = []
        run.step("seller creates a deal", lambda: invite.append(new_deal(seller, "Bici de montaña", "1500")))
        run.shot(seller, "vendedor-creo")

        def seller_cancels() -> None:
            btn(seller, "Cancelar trato").click()
            expect(seller.get_by_text("la invitación deja de funcionar")).to_be_visible()
            run.shot(seller, "confirma-cancelar")
            btn(seller, "Sí, cancelar").click()
            expect(seller.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(seller.get_by_text("Cancelaste este trato.")).to_be_visible()

        run.step("Cancelar trato asks to confirm; Sí, cancelar shows 'Trato cancelado'", seller_cancels)
        run.shot(seller, "vendedor-cancelado")
        buyer = run.phone("buyer")
        pages.append(buyer)

        def invite_cancelled() -> None:
            buyer.goto(invite[0])
            expect(buyer.get_by_role("heading", name="Este trato se canceló")).to_be_visible()
            _assert(btn(buyer, "Firmar trato").count() == 0, "the buyer can still sign a cancelled deal")

        run.step("the buyer's invite shows 'Este trato se canceló' and no way to sign", invite_cancelled)
        run.shot(buyer, "invitacion-cancelada")
        second: list[str] = []
        run.step("seller creates a second deal", lambda: second.append(new_deal(seller, "Guitarra eléctrica", "2500")))
        buyer2 = run.phone("buyer2")
        pages.append(buyer2)

        def buyer_joins() -> None:
            buyer2.goto(second[0])
            expect(btn(buyer2, "Firmar trato")).to_be_visible()
            sign_contract(buyer2)
            expect(btn(buyer2, "Cancelar trato")).to_be_visible()

        run.step("the buyer opens the invite and signs", buyer_joins)
        run.shot(buyer2, "comprador-firmo")

        def buyer_declines() -> None:
            btn(buyer2, "Cancelar trato").click()
            btn(buyer2, "Sí, cancelar").click()
            expect(buyer2.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(buyer2.get_by_text("Cancelaste este trato.")).to_be_visible()

        run.step("the buyer cancels and sees 'Trato cancelado'", buyer_declines)
        run.shot(buyer2, "comprador-cancelo")

        def seller_sees() -> None:
            expect(seller.get_by_role("heading", name="Trato cancelado")).to_be_visible()
            expect(seller.get_by_text("Quien compra canceló este trato.")).to_be_visible()

        run.step("the seller's screen says the buyer cancelled", seller_sees)
        run.shot(seller, "vendedor-ve-cancelacion")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def receipt(run: Run) -> bool:
    """A deal is released; both parties open Ver comprobante; a stranger is refused; print hides the tab bar."""
    base, failed, pages = run.server.base, None, []
    full_hash = re.compile(r"^[0-9a-f]{64}$")
    try:
        seller = run.phone("seller")
        pages.append(seller)
        run.step("seller continues as guest", lambda: continue_as_guest(seller, base))
        invite: list[str] = []
        shown: list[str] = []

        def create_and_sign() -> None:
            invite.append(new_deal(seller, "Bici de montaña", "1500"))
            expect(seller.locator("#huella")).to_have_text(full_hash)
            shown.append(seller.locator("#huella").inner_text())
            sign_contract(seller)

        run.step("seller creates a deal, reads its 64-character fingerprint and signs", create_and_sign)
        buyer = run.phone("buyer")
        pages.append(buyer)
        run.step(
            "buyer opens the invite and signs",
            lambda: (
                buyer.goto(invite[0]),
                expect(btn(buyer, "Firmar trato")).to_be_visible(),
                expect(buyer.locator("#huella")).to_have_text(shown[0]),
                sign_contract(buyer, last=True),
            ),
        )
        run.step(
            "Simular pago funds the deal",
            lambda: (
                buyer.get_by_role("button", name=re.compile("Simular pago")).click(),
                expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible(),
            ),
        )

        def release() -> None:
            btn(buyer, "Ya lo tengo, mostrar QR").click()
            for i in range(3):
                buyer.check(f"#c{i}")
            btn(buyer, "Ya lo tengo, mostrar QR").click()
            expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
            seller.fill("#pase", (buyer.locator("details p.mono").text_content() or "").strip())
            btn(seller, "Confirmar con el código").click()
            expect(seller.get_by_role("heading", name=re.compile(r"Recibes \$1,500"))).to_be_visible()
            expect(buyer.get_by_role("heading", name=re.compile(r"Quien vende recibió \$1,500"))).to_be_visible()

        run.step("buyer shows the pass, seller enters it: the deal is released", release)

        def open_receipt(who: str, page: Page) -> None:
            page.get_by_role("link", name="Ver comprobante").click()
            expect(page.get_by_role("article", name="Comprobante del trato")).to_be_visible()
            expect(page.locator("#huella")).to_have_text(shown[0])
            expect(page.get_by_text("Se liberó a quien vende")).to_be_visible()
            expect(page.get_by_text("Firma · quien vende")).to_be_visible()
            expect(page.get_by_text("Firma · quien compra")).to_be_visible()
            run.shot(page, f"comprobante-{who}")

        run.step(
            "seller: Ver comprobante shows the same fingerprint, signatures and release",
            lambda: open_receipt("vendedor", seller),
        )
        run.step(
            "buyer: Ver comprobante shows the same fingerprint, signatures and release",
            lambda: open_receipt("comprador", buyer),
        )

        def stranger_refused() -> None:
            stranger = run.phone("stranger")
            pages.append(stranger)
            stranger.goto(f"{base}/#/trato/{deal_id_of(invite[0])}/comprobante")
            expect(stranger.get_by_text("Este trato no es tuyo.")).to_be_visible()
            _assert(stranger.locator("#huella").count() == 0, "a stranger sees the contract fingerprint")
            _assert(stranger.get_by_text("Comprobante de trato").count() == 0, "a stranger sees the receipt")
            run.shot(stranger, "comprobante-extrano")

        run.step("the receipt route without a party token is refused", stranger_refused)

        def print_hides_tabs() -> None:
            seller.goto(base + "/#/historial")
            expect(seller.locator("#tabs")).to_be_visible()
            seller.emulate_media(media="print")
            expect(seller.locator("#tabs")).to_be_hidden()
            run.shot(seller, "impresion-sin-tabs")
            seller.emulate_media(media="screen")
            seller.goto(f"{base}/#/trato/{deal_id_of(invite[0])}/comprobante")
            expect(btn(seller, "Guardar o imprimir")).to_be_visible()
            seller.emulate_media(media="print")
            expect(btn(seller, "Guardar o imprimir")).to_be_hidden()
            expect(seller.locator("header.barra")).to_be_hidden()
            run.shot(seller, "impresion-comprobante")

        run.step("print layout hides the tab bar, the header and the print button", print_hides_tabs)
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def dispute(run: Run) -> bool:
    """A mediator is pinned, the seller reports from the scan screen, the buyer answers, the mediator releases from
    Mediación with a passkey, both parties see the ruling and the receipt, and the seller's record stays at 0."""
    base, failed, pages = run.server.base, None, []
    note = "La foto y la charla muestran la entrega"
    try:
        mediator = run.phone("mediator", passkey=True)
        pages.append(mediator)

        def pin() -> None:
            sign_up_passkey(mediator, base, "Mona Mediadora")
            status = mediator.evaluate(
                """async () => (await fetch("/dev/mediator", {method: "POST", headers: {"x-trato-session":
                JSON.parse(localStorage.getItem("tratoseguro:account")).session}})).status"""
            )
            _assert(status == 200, f"POST /dev/mediator answered {status}")
            mediator.goto(base + "/#/cuenta")
            mediator.reload()
            open_section(mediator, "mediacion")
            expect(mediator.locator("#ir-mediacion")).to_be_visible()

        run.step("a signed-in account is pinned as mediator: Cuenta offers Mediación", pin)
        run.shot(mediator, "cuenta-mediacion")
        seller = run.phone("seller", passkey=True)
        buyer = run.phone("buyer")
        pages.extend([seller, buyer])
        deal: list[str] = []

        def fund() -> None:
            sign_up_passkey(seller, base, "Vera Vende")
            invite = new_deal(seller, "Bici de montaña", "1500")
            deal.append(deal_id_of(invite))
            sign_contract(seller)
            buyer.goto(invite)
            expect(btn(buyer, "Firmar trato")).to_be_visible()
            sign_contract(buyer, last=True)
            buyer.get_by_role("button", name=re.compile("Simular pago")).click()
            expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()

        run.step("seller and buyer sign, buyer pays: money guarded", fund)

        def report() -> None:
            expect(seller.locator("#pase")).to_be_visible()
            btn(seller, "Reportar un problema").click()
            seller.fill("#relato", "Le entregué la bici en el café y no confirmó.")
            btn(seller, "Pedir revisión").click()
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            expect(buyer.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()

        run.step("seller reports from the scan screen; both see the dispute", report)
        run.shot(seller, "vendedor-disputa")

        def mediator_waits() -> None:
            mediator.goto(base + "/#/mediacion")
            expect(mediator.locator("[data-grupo='Esperando respuesta']")).to_contain_text("Bici de montaña")
            mediator.locator("[data-grupo='Esperando respuesta']").get_by_role("link").click()
            expect(mediator.locator("article[data-lado=SELLER]")).to_contain_text("Le entregué la bici")

        run.step("Mediación lists the case under Esperando respuesta and opens it", mediator_waits)
        run.shot(mediator, "mediacion-esperando")

        def buyer_answers() -> None:
            btn(buyer, "Agregar evidencia").click()
            buyer.fill("#relato", "Nunca me la entregaron.")
            btn(buyer, "Enviar evidencia").click()
            expect(buyer.locator("article[data-lado=BUYER]")).to_have_count(1)

        run.step("buyer answers with their side", buyer_answers)

        def refused_then_ruled() -> None:
            mediator.goto(base + "/#/mediacion")
            ready = mediator.locator("[data-grupo='Lista para decidir']")
            expect(ready).to_contain_text("Bici de montaña")
            ready.get_by_role("link").click()
            expect(mediator.locator("article[data-lado]")).to_have_count(2)
            btn(mediator, "Confirmar con mi huella").click()
            expect(mediator.get_by_text("Elige a quién")).to_be_visible()
            mediator.locator("[data-fallo=RELEASE]").click()
            mediator.fill("#nota", note)
            expect(mediator.get_by_text("Ambas partes leerán este motivo.")).to_be_visible()
            run.shot(mediator, "caso-listo")
            btn(mediator, "Confirmar con mi huella").click()
            expect(mediator.locator("#decision")).to_have_text("Se liberó a quien vende.")

        run.step(
            "the case moves to Lista para decidir; an empty choice is refused; the passkey rules", refused_then_ruled
        )
        run.shot(mediator, "caso-resuelto")

        def parties_see_it() -> None:
            seller.goto(f"{base}/#/trato/{deal[0]}")
            expect(seller.get_by_text("Recibes $1,500")).to_be_visible()
            expect(buyer.locator("#decision")).to_contain_text("El equipo decidió liberar el dinero a quien vende.")
            for page in (seller, buyer):
                expect(page.locator("#motivo")).to_contain_text(note)
                page.get_by_role("link", name="Ver comprobante").click()
                expect(page.locator("#disputa")).to_contain_text("Lo decidió el equipo.")

        run.step("both parties see the ruling, its note and the receipt", parties_see_it)
        run.shot(seller, "comprobante-vendedor")
        run.shot(buyer, "comprobante-comprador")

        def record_stays_zero() -> None:
            seller.goto(base + "/#/cuenta")
            open_section(seller, "tratos")
            expect(seller.locator("#reputacion")).to_have_text("0")

        run.step("the seller's tratos cerrados sin disputa stays at 0", record_stays_zero)
        run.shot(seller, "cuenta-cero")
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def welcome(run: Run) -> bool:
    """Bienvenida, the first-run tour and its pop-up in light and dark; "No volver a repetir" is kept by the account."""
    base, failed, pages = run.server.base, None, []
    try:
        for scheme in ("light", "dark"):
            page = run.phone(scheme, scheme=scheme, passkey=True)
            pages.append(page)
            run.step(
                f"{scheme}: a signed-out person sees Bienvenida",
                lambda p=page: (
                    p.goto(base),
                    expect(p.get_by_role("heading", name="Tu dinero, bien cuidado")).to_be_visible(),
                    expect(btn(p, "Crear cuenta")).to_be_visible(),
                    expect(btn(p, "Iniciar sesión")).to_be_visible(),
                ),
            )
            run.shot(page, f"bienvenida-{scheme}")

            def tour(p: Page = page) -> None:
                p.goto(base)
                btn(p, "Crear cuenta").click()
                p.fill("#nombre", "Ana Recorrido")
                p.check("#acepto-privacidad")
                btn(p, "Crear con huella o cara").click()
                expect(btn(p, "Saltar")).to_be_visible()
                btn(p, "Siguiente").click()
                expect(p.get_by_text("2 de 4", exact=True)).to_be_visible()

            run.step(f"{scheme}: a new account lands on the tour", tour)
            run.shot(page, f"recorrido-{scheme}")
            run.step(
                f"{scheme}: Saltar opens the pop-up",
                lambda p=page: (btn(p, "Saltar").click(), expect(p.get_by_role("dialog")).to_be_visible()),
            )
            run.shot(page, f"popup-{scheme}")
        page = pages[0]
        run.step(
            "Ahora no leaves, and the tour is back at the next sign-in",
            lambda: (
                btn(page, "Ahora no").click(),
                expect(page.get_by_role("heading", name="Hola, Ana Recorrido")).to_be_visible(),
                sign_out(page),
                btn(page, "Iniciar sesión").click(),
                btn(page, "Entrar con huella o cara").click(),
                expect(btn(page, "Saltar")).to_be_visible(),
            ),
        )
        run.step(
            "No volver a repetir is kept: the next sign-in goes straight to Inicio",
            lambda: (
                btn(page, "Saltar").click(),
                btn(page, "No volver a repetir").click(),
                expect(page.get_by_role("heading", name="Hola, Ana Recorrido")).to_be_visible(),
                sign_out(page),
                btn(page, "Iniciar sesión").click(),
                btn(page, "Entrar con huella o cara").click(),
                expect(page.get_by_role("heading", name="Hola, Ana Recorrido")).to_be_visible(),
            ),
        )
        run.step(
            "Cuenta offers the tour again",
            lambda: (
                page.goto(base + "/#/cuenta"),
                open_section(page, "ayuda"),
                btn(page, "Ver el recorrido otra vez").click(),
                expect(btn(page, "Saltar")).to_be_visible(),
            ),
        )
    except Failed as f:
        failed = f
    return run.finish(failed, pages)


def _assert(cond: bool, why: str) -> None:
    if not cond:
        raise AssertionError(why)


JOURNEYS: dict[str, Callable[[Run], bool]] = {
    "passkey": passkey,
    "email": email,
    "recovery": recovery,
    "proof": proof,
    "email-change": email_change,
    "hide": hide,
    "photos": photos,
    "contract": contract,
    "theme": theme,
    "pay-release": pay_release,
    "cancel": cancel,
    "receipt": receipt,
    "dispute": dispute,
    "welcome": welcome,
}


# ---------------------------------------------------------------- entry


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("journey", choices=[*JOURNEYS, "all", "doctor", "list"])
    ap.add_argument("--out", type=Path, help="directory for screenshots, ARIA snapshots, result.json and server.log")
    ap.add_argument("--headed", action="store_true", help="show the browser (needs a display)")
    args = ap.parse_args()
    if args.journey == "list":
        print("\n".join(JOURNEYS))
        return 0
    if args.out is None:
        ap.error("--out <dir> is required: say where the evidence goes")
    out: Path = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    server = DevServer(out / "server.log")
    results: dict[str, bool] = {}
    try:
        server.wait_ready()
        print(f"dev server up at {server.base} (pid {server.proc.pid}, log {out / 'server.log'})")
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=not args.headed)
            except Exception as e:
                print(f"{CHROMIUM_HELP}\n  Playwright said: {str(e).strip().splitlines()[0]}", file=sys.stderr)
                return 2
            if args.journey == "doctor":
                page = browser.new_page()
                page.goto(server.base)
                ok = page.get_by_role("button", name="Crear cuenta").count() == 1
                print(f"doctor: playwright ok, chromium {browser.version}, server {server.base} serves the app: {ok}")
                browser.close()
                return 0 if ok else 1
            names = list(JOURNEYS) if args.journey == "all" else [args.journey]
            for name in names:
                print(f"== {name}")
                results[name] = JOURNEYS[name](Run(name, out, browser, server))
            browser.close()
    finally:
        server.stop()
    bad = [n for n, ok in results.items() if not ok]
    print(
        f"\n{len(results) - len(bad)}/{len(results)} journeys passed" + (f"; FAILED: {', '.join(bad)}" if bad else "")
    )
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
