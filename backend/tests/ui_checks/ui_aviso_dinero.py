# pyright: reportMissingImports=false
"""F-41: Cuenta's money notice tells the truth in each mode. With demo: true the CoDi charges are real and only
the release is simulated; with demo: false (FakePey) nothing real moves.

Run: python3 backend/tests/ui_checks/ui_aviso_dinero.py
"""

from __future__ import annotations

import json
import sys

from harness import Ctx, open_section, run, session
from playwright.sync_api import BrowserContext, expect

PASSWORD = "una clave larga de prueba 2026"


def with_demo(ctx: BrowserContext, demo: bool) -> None:
    def patch(route):
        body = {**route.fetch().json(), "demo": demo}
        route.fulfill(content_type="application/json", body=json.dumps(body))

    ctx.route("**/config.json", patch)


def signed_in(c: Ctx, demo: bool, email: str):
    status, pending = c.server.api(
        "POST", "/auth/email/register", {"email": email, "password": PASSWORD, "displayName": "Ana"}
    )
    assert status == 202, (status, pending)
    code = [m for m in c.server.get("/dev/mail")["mail"] if m["to"] == email][-1]["code"]
    status, made = c.server.api(
        "POST", "/auth/email/verify", {"email": email, "pendingId": pending["pendingId"], "code": code}
    )
    assert status == 200, (status, made)
    ctx, page = c.phone()
    with_demo(ctx, demo)
    account = json.dumps({"session": made["session"], "name": "Ana"})
    ctx.add_init_script(f"localStorage.setItem('tratoseguro:account', {json.dumps(account)});")
    page.goto(c.server.base + "/#/cuenta")
    open_section(page, "avisos")
    return page


def main() -> int:
    with session() as c:

        def demo_says_charges_are_real() -> str | None:
            page = signed_in(c, True, "demo@ejemplo.test")
            notice = page.locator("#aviso-dinero")
            expect(notice).to_contain_text("Los cobros CoDi son reales")
            expect(notice).to_contain_text("La liberación del dinero es simulada")
            expect(notice).not_to_contain_text("no se mueve dinero real")
            c.shot(page, "F-41-aviso-demo")
            return None

        def fake_pey_says_money_is_simulated() -> str | None:
            page = signed_in(c, False, "local@ejemplo.test")
            expect(page.locator("#aviso-dinero")).to_contain_text("Dinero simulado")
            return None

        return run(
            {
                "demo: Cuenta says the CoDi charges are real": demo_says_charges_are_real,
                "no demo: Cuenta says the money is simulated": fake_pey_says_money_is_simulated,
            },
            c,
        )


if __name__ == "__main__":
    sys.exit(main())
