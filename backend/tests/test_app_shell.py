"""The full app shell (F-14): every screen and asset is reachable and precached, the service worker never
caches account routes, and the tab bar only links to screens in the table."""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
app_js = (WEB / "app.js").read_text()
sw = (WEB / "sw.js").read_text()
index = (WEB / "index.html").read_text()


def shell() -> list[str]:
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block
    return re.findall(r'"([^"]+)"', block.group(1))


def table_keys() -> set[str]:
    block = re.search(r"const PAGES = \{(.*?)\n\};", app_js, re.S)
    assert block, "app.js must declare const PAGES"
    return set(re.findall(r'^\s*"(/[a-z]*)":', block.group(1), re.M))


def test_every_module_the_app_imports_is_precached_and_exists() -> None:
    modules = set(re.findall(r'from "\./([\w.-]+\.js)"', app_js))
    assert {"api.js", "passkey.js"} <= modules
    for m in modules:
        assert m in shell(), m
        assert (WEB / m).is_file(), m


def test_every_precached_path_exists() -> None:
    for p in shell():
        assert (WEB / ("index.html" if p == "./" else p)).is_file(), p


def test_every_asset_the_pages_name_is_precached() -> None:
    named = set(re.findall(r'(?:img\("|assets/)([a-z0-9-]+)', app_js))
    for name in named:
        path = f"assets/{name}.svg"
        if (WEB / path).is_file():
            assert path in shell(), path


def test_service_worker_never_caches_account_or_deal_routes() -> None:
    live = re.search(r"const LIVE = (/.*/);", sw)
    assert live
    pattern = re.compile(live.group(1).strip("/").replace("\\/", "/"))
    for path in ("/auth/login/options", "/me", "/me/deals", "/deals/abc", "/dev/pay/x", "/config.json"):
        assert pattern.search(path), path
    assert not pattern.search("/app.js")


def test_tab_bar_links_resolve_to_screens_in_the_table() -> None:
    tabs = re.search(r"const TABS = \[(.*?)\n\];", app_js, re.S)
    assert tabs
    linked = set(re.findall(r'\["(/[a-z]*)"', tabs.group(1)))
    assert {"/", "/historial", "/cuenta", "/nuevo"} <= linked
    assert linked <= table_keys(), linked - table_keys()
    assert 'id="tabs"' in index


def test_every_screen_has_a_renderer_and_welcome_is_reachable() -> None:
    keys = table_keys()
    assert {"/", "/historial", "/cuenta", "/bienvenida", "/nuevo"} <= keys
    for fn in ("bienvenida", "inicio", "historial", "cuenta"):
        assert re.search(rf"(async )?function {fn}\(", app_js), fn
