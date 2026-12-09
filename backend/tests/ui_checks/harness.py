# pyright: reportMissingImports=false
"""Shared helpers for the ui_checks scripts: a dev server on a free port (moto + FakePey, empty table),
a phone-sized Chromium, and PASS/FAIL printing. Not collected by pytest (no test_ prefix).
Run one script:  python3 backend/tests/ui_checks/ui_links.py   (needs Python Playwright + Chromium)."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from playwright.sync_api import BrowserContext, Page, Playwright, expect, sync_playwright

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("OUT", ROOT / ".agents/runs/B-4-ui"))
PHONE = {"viewport": {"width": 390, "height": 844}, "locale": "es-MX", "is_mobile": True, "has_touch": True}
HEX32 = re.compile(r"#/trato/([0-9a-f]{32})$")


class Server:
    def __init__(self, script: str = "backend/tests/dev_server.py", extra_env: dict[str, str] | None = None) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.base = f"http://localhost:{self.port}"
        env = {
            **os.environ,
            "PORT": str(self.port),
            "PYTHONUTF8": "1",
            "PYTHONPATH": str(ROOT / "backend"),
            **(extra_env or {}),
        }
        self.proc = subprocess.Popen(  # noqa: S603
            [str(ROOT / ".venv/bin/python"), str(ROOT / script)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                if self.get("/config.json").get("dev") is True:
                    return
            except OSError:
                time.sleep(0.3)
        self.stop()
        raise SystemExit("dev server did not start")

    def get(self, path: str) -> dict:
        with urllib.request.urlopen(self.base + path, timeout=5) as r:  # noqa: S310
            return json.loads(r.read())

    def api(self, method: str, path: str, body: dict | None = None, token: str = "") -> tuple[int, dict]:
        headers = {"content-type": "application/json", **({"authorization": f"Bearer {token}"} if token else {})}
        req = urllib.request.Request(  # noqa: S310
            self.base + path, method=method, data=json.dumps(body or {}).encode(), headers=headers
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:  # noqa: S310
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def stop(self) -> None:
        self.proc.terminate()  # by its own pid, never pkill
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


class Ctx:
    def __init__(self, server: Server, pw: Playwright) -> None:
        self.server, self.browser = server, pw.chromium.launch()
        self.errors: list[str] = []
        OUT.mkdir(parents=True, exist_ok=True)

    def phone(self) -> tuple[BrowserContext, Page]:
        ctx = self.browser.new_context(**PHONE)
        ctx.set_default_timeout(15000)
        page = ctx.new_page()
        self.watch(page)
        return ctx, page

    def watch(self, page: Page) -> None:
        page.on("pageerror", lambda e: self.errors.append(str(e)))

    def shot_path(self, name: str, ext: str = "png") -> Path:
        return OUT / f"{name}.{ext}"

    def shot(self, page: Page, name: str) -> str:
        path = self.shot_path(name)
        page.screenshot(path=str(path), full_page=True)
        return str(path)


@contextmanager
def session(server: Server | None = None) -> Iterator[Ctx]:
    server = server or Server()
    try:
        with sync_playwright() as pw:
            expect.set_options(timeout=15000)
            c = Ctx(server, pw)
            try:
                yield c
            finally:
                c.browser.close()
    finally:
        server.stop()


def guest(c: Ctx, page: Page) -> None:
    page.goto(c.server.base + "/#/")
    page.get_by_role("button", name="Seguir sin cuenta").click()
    expect(page.locator("#tabs")).to_be_visible()


def leave_tour(page: Page) -> None:
    """A new account starts in the tour: skip it and ask never to see it again, so the check can go on to Inicio."""
    page.get_by_role("button", name="Saltar").click()
    page.get_by_role("button", name="No volver a repetir").click()


def open_section(page: Page, key: str) -> None:
    """Cuenta is a list of closed sections (perfil, seguridad, tratos, avisos, mediacion, ayuda): open one to use it."""
    section = page.locator(f'details[data-sec="{key}"]')
    expect(section).to_be_visible()
    if section.get_attribute("open") is None:
        section.locator(":scope > summary").click()
    expect(section).to_have_attribute("open", "")


def stored(page: Page) -> dict:
    return json.loads(page.evaluate("localStorage.getItem('tratoseguro:v1') || '{}'")).get("deals", {})


def create_deal(c: Ctx, page: Page, title: str = "Bici rodada 29", amount: str = "1500") -> tuple[str, dict]:
    page.goto(c.server.base + "/#/nuevo/general")
    page.fill("#titulo", title)
    page.fill("#monto", amount)
    page.get_by_role("button", name="Crear trato").click()
    page.wait_for_url(HEX32)
    deal_id = page.url.rsplit("/", 1)[1]
    expect(page.get_by_role("heading", name="Invita a quien compra")).to_be_visible()
    return deal_id, stored(page)[deal_id]


def sign(page: Page, name: str = "Ana Pérez") -> None:
    page.check("#acepto")
    page.fill("#firma-nombre", name)
    page.get_by_role("button", name="Firmar trato").click()


def funded_deal(c: Ctx) -> tuple[str, Page, Page]:
    """Seller (guest) and buyer (invite) sign, buyer pays with Simular pago. Returns (deal id, seller, buyer)."""
    _, seller = c.phone()
    guest(c, seller)
    deal_id, d = create_deal(c, seller)
    sign(seller)
    _, buyer = c.phone()
    buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
    expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
    sign(buyer)
    buyer.get_by_role("button", name=re.compile("Simular pago")).click()
    expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
    return deal_id, seller, buyer


Check = Callable[[], str | None]  # returns None on PASS, or why it failed


def run(checks: dict[str, Check], c: Ctx) -> int:
    """Run every check, print `PASS|FAIL <name>` and return the exit code (1 on any FAIL)."""
    failed = 0
    for name, fn in checks.items():
        try:
            why = fn()
        except Exception as e:  # a crash is a FAIL with its reason, never a skip
            why = f"{type(e).__name__}: {str(e).splitlines()[0][:200]}"
        print(("PASS " if why is None else "FAIL ") + name + ("" if why is None else f" -- {why}"))  # noqa: T201
        failed += why is not None
    for e in c.errors:
        print("FAIL uncaught JS error -- " + e[:200])  # noqa: T201
        failed += 1
    sys.stdout.flush()
    return 1 if failed else 0
