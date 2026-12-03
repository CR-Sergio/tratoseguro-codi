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
    table = re.search(r"const PAGES = \{(.*?)\};", app, re.S)
    assert table, "web/app.js must declare const PAGES"
    return {m.strip().strip('"') for m in re.findall(r'(?:^|,)\s*("[^"]*"|\w+)\s*(?=:|,|$)', table.group(1))}


def shell() -> list[str]:
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block
    return re.findall(r'"([^"]+)"', block.group(1))


def test_the_four_screens_and_create_are_in_the_page_table() -> None:
    assert {"", "bienvenida", "historial", "cuenta", "nuevo"} <= page_keys()


def test_every_tab_link_resolves_to_a_screen() -> None:
    nav = re.search(r'<nav id="tabs".*?</nav>', html, re.S)
    assert nav, "index.html must have the #tabs bar"
    links = re.findall(r'href="#/([a-z]*)"', nav.group(0))
    assert {"", "historial", "cuenta", "nuevo"} <= set(links)
    assert set(links) <= page_keys(), set(links) - page_keys()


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
