"""The full app shell (F-14): every screen is reachable from the page table and the tab bar, every file the
pages load is precached, and the service worker never caches the account or deal APIs."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
app = (WEB / "app.js").read_text()
html = (WEB / "index.html").read_text()
sw = (WEB / "sw.js").read_text()


def page_keys() -> set[str]:
    return {k.strip('"') for k in re.findall(r'^  ("[^"]*"|\w+): \{ render:', pages_table(), re.M)}


def pages_table() -> str:
    table = re.search(r"const PAGES = \{(.*?)\n\};", app, re.S)
    assert table, "web/app.js must declare const PAGES"
    return table.group(1)


def function_body(name: str) -> str:
    m = re.search(rf"^(?:async )?function {name}\(.*?^\}}", app, re.S | re.M)
    assert m, f"web/app.js must define {name}"
    return m.group(0)


def shell() -> list[str]:
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block
    return re.findall(r'"([^"]+)"', block.group(1))


def test_the_four_screens_and_create_are_in_the_page_table() -> None:
    assert {"", "bienvenida", "historial", "cuenta", "nuevo"} <= page_keys()


def test_tab_bar_is_drawn_from_the_page_table() -> None:
    nav = re.search(r'<nav id="tabs".*?</nav>', html, re.S)
    assert nav, "index.html must have the #tabs bar"
    assert "<a " not in nav.group(0), "tab links come from PAGES, not from index.html"
    tabs = {k.strip('"') for k in re.findall(r'^  ("[^"]*"|\w+): \{ render: \w+, tab:', pages_table(), re.M)}
    assert {"", "historial", "cuenta", "nuevo"} <= tabs <= page_keys()
    assert "const TABS" in app and "function drawTabs" in app


def test_historial_shows_the_deal_title() -> None:
    row = re.search(r"const dealRow = .*?;\n", app, re.S)
    assert row and re.search(r'class: "titulo" \}, d\.title', row.group(0)), "dealRow must show d.title"
    assert "dealRow(d" in function_body("historyCard"), "historyCard must draw each deal with dealRow"
    assert "historyCard(d)" in function_body("historial")


def test_every_file_the_page_loads_is_precached() -> None:
    loaded = set(re.findall(r'(?:href|src)="([a-z][\w./-]*\.(?:js|css|svg|png|webmanifest))"', html))
    loaded |= set(re.findall(r'from "\./([\w.-]+\.js)"', app))
    missing = {p for p in loaded if p not in shell()}
    assert not missing, f"add to SHELL in web/sw.js: {sorted(missing)}"
    for p in shell():
        assert (WEB / (p if p != "./" else "index.html")).is_file(), p


def test_service_worker_never_caches_account_or_deal_apis() -> None:
    live = re.search(r"const LIVE = /(.*)/;", sw)
    assert live
    pattern = re.compile(live.group(1).replace("\\/", "/"))
    for path in ("/auth/login/options", "/me", "/me/deals", "/deals/abc", "/dev/pay/x", "/config.json"):
        assert pattern.search(path), path
    for p in shell():
        assert not re.match(r"(auth|me|deals|dev)(/|$)", p), p


def test_session_header_is_sent_by_the_api_client_and_never_logged() -> None:
    api = (WEB / "api.js").read_text()
    assert '"x-trato-session"' in api
    assert "console." not in api and "console." not in app
