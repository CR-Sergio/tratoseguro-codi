# pyright: reportMissingImports=false
"""F-31: the seller and the buyer use a dispute from the phone app. Report from the scan screen with a photo,
answer, see the case with both entries, read the ruling, the lapse and the pass release in their own words.
Run: python3 backend/tests/ui_checks/ui_dispute_party.py   (screenshots in .agents/runs/F-31-ui)"""

from __future__ import annotations

import os
import re
import struct
import sys
import tempfile
import time
import zlib
from pathlib import Path

os.environ.setdefault("OUT", str(Path(__file__).resolve().parents[3] / ".agents/runs/F-31-ui"))
from harness import Ctx, Server, create_deal, run, session, sign, stored
from playwright.sync_api import Page, expect
from ui_counterpart import seller_with_account

SERVER = "backend/tests/ui_checks/dispute_server.py"
STATEMENT = "Le entregué el teléfono en el café y no lo confirmó."
REPLY = "Nunca me lo entregaron, solo me mostraron la caja."


def png() -> str:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + bytes([200, 120, 40]) * 16 for _ in range(16))
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 16, 16, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )
    path = Path(tempfile.mkdtemp()) / "prueba.png"
    path.write_bytes(data)
    return str(path)


def funded(c: Ctx, seller: Page | None = None, buyer: Page | None = None) -> tuple[str, Page, Page]:
    if seller is None:
        _, seller = c.phone()
        from harness import guest

        guest(c, seller)
    deal_id, d = create_deal(c, seller)
    sign(seller)
    if buyer is None:
        _, buyer = c.phone()
    buyer.goto(f"{c.server.base}/#deal={deal_id}&invite={d['invite']}")
    expect(buyer.get_by_role("button", name="Firmar trato")).to_be_visible()
    sign(buyer)
    buyer.get_by_role("button", name=re.compile("Simular pago")).click()
    expect(buyer.get_by_role("heading", name="Tu dinero está guardado")).to_be_visible()
    expect(
        seller.get_by_role("button", name="Escanear QR de quien compra").or_(seller.locator("#pase"))
    ).to_be_visible()
    return deal_id, seller, buyer


def report(seller: Page, text: str = STATEMENT, photo: bool = True) -> None:
    seller.get_by_role("button", name="Reportar un problema").click()
    expect(seller.get_by_label("¿Qué pasó?")).to_be_visible()
    seller.fill("#relato", text)
    if photo:
        seller.set_input_files("#fotos", png())
        expect(seller.locator(".foto[data-estado=listo]")).to_have_count(1)


def dev(c: Ctx, path: str) -> None:
    status, body = c.server.api("POST", path)
    assert status == 200, (path, status, body)


def api_report(c: Ctx, deal_id: str, seller: Page, text: str = STATEMENT) -> None:
    token = stored(seller)[deal_id]["token"]
    status, body = c.server.api("POST", f"/deals/{deal_id}/dispute", {"statement": text, "photos": []}, token)
    assert status == 200, body


def answer(buyer: Page, text: str = REPLY) -> None:
    buyer.get_by_role("button", name="Agregar evidencia").click()
    buyer.fill("#relato", text)
    buyer.get_by_role("button", name="Enviar evidencia").click()
    expect(buyer.locator("article[data-lado=BUYER]")).to_have_count(1)


def main() -> int:
    code = 0
    with session(Server(SERVER)) as c:

        def hidden_without_mediators() -> str | None:
            _, seller, _ = funded(c)
            seller.route("**/config.json", lambda r: r.fulfill(json={"apiUrl": "", "dev": True, "disputes": False}))
            seller.reload()
            expect(seller.locator("#pase")).to_be_visible()
            if seller.get_by_role("button", name="Reportar un problema").count():
                return "the report button shows while config.disputes is false"
            seller.unroute("**/config.json")
            seller.reload()
            expect(seller.get_by_role("button", name="Reportar un problema")).to_be_visible()
            c.shot(seller, "01-seller-scan-with-report-button")
            return None

        def report_answer_and_follow() -> str | None:
            deal_id, seller, buyer = funded(c)
            report(seller)
            expect(seller.get_by_text("El dinero se queda guardado mientras el equipo revisa.")).to_be_visible()
            expect(seller.get_by_text("Si nadie decide a tiempo")).to_be_visible()
            c.shot(seller, "02-seller-report-form")
            seller.get_by_role("button", name="Pedir revisión").click()
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            expect(seller.get_by_text("En disputa").first).to_be_visible()
            expect(seller.locator("article[data-lado=SELLER] img")).to_have_count(1)
            expect(seller.locator("article[data-lado=SELLER]")).to_contain_text(STATEMENT)
            c.shot(seller, "03-seller-disputed")
            expect(buyer.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            expect(buyer.locator("#te-toca")).to_contain_text("Te toca responder")
            expect(buyer.get_by_role("button", name="Ya lo tengo, mostrar QR")).to_be_visible()
            expect(
                buyer.get_by_text("Si ya tienes el artículo, muéstrale tu QR y el dinero se libera a quien vende.")
            ).to_be_visible()
            c.shot(buyer, "04-buyer-te-toca-responder")
            answer(buyer)
            expect(buyer.locator("#te-toca")).to_have_count(0)
            expect(buyer.locator("article[data-lado]")).to_have_count(2)
            c.shot(buyer, "05-buyer-answered")
            expect(seller.locator("article[data-lado=BUYER]")).to_contain_text(REPLY)
            expect(seller.locator("article[data-lado]")).to_have_count(2)
            order = seller.locator("article[data-lado]").evaluate_all("els => els.map(e => e.dataset.lado)")
            if order != ["SELLER", "BUYER"]:
                return f"entries out of time order: {order}"
            c.shot(seller, "06-seller-sees-both")
            dev(c, f"/dev/rule/{deal_id}?outcome=RELEASE&note=La+foto+y+la+charla+muestran+la+entrega")
            expect(seller.get_by_text("Recibes $1,500")).to_be_visible()
            expect(seller.locator("#motivo")).to_contain_text("La foto y la charla muestran la entrega")
            expect(buyer.locator("#decision")).to_contain_text("El equipo decidió liberar el dinero a quien vende.")
            for page, name in ((seller, "07-seller-ruling-release"), (buyer, "08-buyer-ruling-release")):
                for bad in ("¡Trato", "El trato se canceló"):
                    if page.get_by_text(bad).count():
                        return f"{bad!r} shows on a ruled deal"
                c.shot(page, name)
            seller.get_by_role("link", name="Ver comprobante").click()
            expect(seller.locator("#disputa")).to_contain_text("Lo decidió el equipo.")
            expect(seller.locator("#disputa")).to_contain_text("Quien vende: 1 · Quien compra: 1")
            expect(seller.locator("#disputa")).to_contain_text("La foto y la charla muestran la entrega")
            expect(seller.get_by_text("Se liberó a quien vende: $1,500. El equipo lo decidió.")).to_be_visible()
            c.shot(seller, "09-receipt-dispute-section")
            return None

        def refund_ruling_never_says_cancelled() -> str | None:
            deal_id, seller, buyer = funded(c)
            api_report(c, deal_id, seller)
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            dev(c, f"/dev/rule/{deal_id}?outcome=REFUND&note=No+hay+prueba+de+la+entrega")
            expect(seller.locator("#decision")).to_contain_text("El equipo decidió devolver el dinero a quien compra.")
            expect(buyer.get_by_text("Te regresamos $1,500")).to_be_visible()
            if seller.get_by_text("El trato se canceló").count():
                return "the seller's refund says the deal was cancelled"
            c.shot(seller, "10-seller-ruling-refund")
            return None

        def pass_release_during_a_dispute() -> str | None:
            deal_id, seller, buyer = funded(c)
            api_report(c, deal_id, seller)
            expect(buyer.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            buyer.get_by_role("button", name="Ya lo tengo, mostrar QR").click()
            expect(buyer.get_by_role("heading", name="Que quien vende lo escanee")).to_be_visible()
            c.shot(buyer, "11-buyer-pass-during-dispute")
            seller.fill("#pase", (buyer.locator("details p.mono").text_content() or "").strip())
            seller.get_by_role("button", name="Confirmar con el código").click()
            expect(seller.get_by_text("Recibes $1,500")).to_be_visible()
            expect(seller.get_by_text("La disputa terminó porque quien compra mostró su QR")).to_be_visible()
            if seller.get_by_text("El trato se canceló").count():
                return "a pass release says cancelled"
            c.shot(seller, "12-seller-pass-release")
            seller.get_by_role("link", name="Ver comprobante").click()
            expect(seller.locator("#disputa")).to_contain_text("Quien compra mostró su QR y quien vende lo escaneó.")
            expect(
                seller.get_by_text("Se liberó a quien vende: $1,500. Quien vende escaneó el QR de quien compra.")
            ).to_be_visible()
            return None

        def inicio_for_a_buyer_with_an_account() -> str | None:
            buyer = seller_with_account(c)
            deal_id, seller, buyer = funded(c, None, buyer)
            api_report(c, deal_id, seller)
            buyer.goto(c.server.base + "/#/")
            expect(buyer.get_by_role("heading", name="Te toca a ti")).to_be_visible()
            expect(buyer.locator(".trato-fila", has_text="Te toca responder")).to_have_count(1)
            c.shot(buyer, "13-inicio-te-toca-responder")
            buyer.goto(f"{c.server.base}/#/trato/{deal_id}")
            answer(buyer)
            buyer.goto(c.server.base + "/#/")
            expect(buyer.locator(".trato-fila", has_text="En revisión")).to_have_count(1)
            if buyer.locator(".trato-fila", has_text="Te toca responder").count():
                return "Te toca responder stays after the buyer answered"
            buyer.goto(c.server.base + "/#/historial")
            expect(buyer.get_by_text("El dinero sigue guardado mientras el equipo revisa.")).to_be_visible()
            c.shot(buyer, "14-historial-disputed")
            return None

        code = run(
            {
                "the report button is hidden while config.disputes is false": hidden_without_mediators,
                "seller reports, buyer answers, both follow the case, a ruling ends it": report_answer_and_follow,
                "a refund ruling never says the deal was cancelled": refund_ruling_never_says_cancelled,
                "a release by the pass during a dispute is a release, not a mix-up": pass_release_during_a_dispute,
                "Inicio and Historial: Te toca responder, En revisión": inicio_for_a_buyer_with_an_account,
            },
            c,
        )

    env = {"MEETUP_MS": "30000", "DECISION_MS": "4000", "ANSWER_MS": "2000"}
    with session(Server(SERVER, env)) as c:

        def lapse() -> str | None:
            deal_id, seller, buyer = funded(c)
            report(seller)
            seller.get_by_role("button", name="Pedir revisión").click()
            expect(seller.get_by_role("heading", name="Algo no cuadra. Lo revisamos juntos.")).to_be_visible()
            line = "Nadie decidió a tiempo. El dinero regresó a quien compra, como dicen las reglas."
            stop = time.time() + 60
            while time.time() < stop and not seller.get_by_text(line).count():
                dev(c, f"/dev/dispute-lapse/{deal_id}")
                time.sleep(2)
            expect(seller.locator("#decision")).to_have_text(line)
            expect(buyer.locator("#decision")).to_have_text(line)
            expect(buyer.get_by_text("Te regresamos $1,500")).to_be_visible()
            for page, name in ((seller, "15-seller-lapse"), (buyer, "16-buyer-lapse")):
                for bad in ("¡Trato", "El trato se canceló"):
                    if page.get_by_text(bad).count():
                        return f"{bad!r} shows on a lapsed dispute"
                c.shot(page, name)
            seller.get_by_role("link", name="Ver comprobante").click()
            expect(seller.locator("#disputa")).to_contain_text(
                "Nadie decidió a tiempo, así que el dinero regresó a quien compra."
            )
            expect(seller.get_by_text("Se reembolsó a quien compra: $1,500. " + line)).to_be_visible()
            c.shot(seller, "17-receipt-lapse")
            return None

        code = max(code, run({"the dispute lapses: both see the lapse copy and the receipt section": lapse}, c))
    return code


if __name__ == "__main__":
    sys.exit(main())
