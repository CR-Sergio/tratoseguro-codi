"""The app around the deal: every screen is in the SCREENS/PAGES tables, the tab bar points at them,
the service worker precaches the shell and never caches account or money routes."""

import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
app = (WEB / "app.js").read_text()
html = (WEB / "index.html").read_text()
sw = (WEB / "sw.js").read_text()
api = (WEB / "api.js").read_text()


def pages() -> set[str]:
    block = re.search(r"const PAGES = \{(.*?)\n\};", app, re.S)
    assert block, "app.js must declare const PAGES"
    return set(re.findall(r'^\s*"(/[a-z]*)":', block.group(1), re.M))


def tab_hrefs() -> list[str]:
    nav = re.search(r'<nav id="tabs".*?</nav>', html, re.S)
    assert nav, "index.html must have the tab bar"
    return re.findall(r'href="#(/[a-z]*)"', nav.group(0))


def test_the_four_screens_exist_in_the_pages_table() -> None:
    assert {"/", "/historial", "/cuenta", "/bienvenida", "/nuevo"} <= pages()


def test_every_tab_links_to_a_screen_in_the_table() -> None:
    hrefs = tab_hrefs()
    assert set(hrefs) == {"/", "/historial", "/nuevo", "/cuenta"}
    assert set(hrefs) <= pages()


def test_every_hash_link_in_the_app_resolves() -> None:
    links = set(re.findall(r'href: "#(/[a-z]*)"', app)) | set(re.findall(r'location\.hash = "#(/[a-z]*)"', app))
    assert links <= pages() | {"/trato"}, links - pages()


def test_the_shell_is_precached_and_exists() -> None:
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block
    shell = re.findall(r'"([^"]+)"', block.group(1))
    for needed in ("index.html", "app.js", "api.js", "styles.css", "tokens.css"):
        assert needed in shell, needed
    for path in shell:
        assert path == "./" or (WEB / path).is_file(), path


def test_the_service_worker_never_caches_account_or_money_routes() -> None:
    live = re.search(r"const LIVE = /(.*)/;", sw)
    assert live
    rx = re.compile(live.group(1).replace(r"\/", "/"))
    for path in ("/auth/login/options", "/me", "/me/deals", "/deals/abc", "/dev/pay/x", "/config.json"):
        assert rx.search(path), path
    for path in ("/app.js", "/index.html", "/styles.css"):
        assert not rx.search(path), path


def test_the_session_travels_as_a_header_and_never_in_a_url() -> None:
    assert '"x-trato-session"' in api
    assert not re.search(
        r"session[^\n]*\?", api.split("export const api")[1].split("export const passkeysSupported")[0]
    )


def test_passkey_fallback_offers_to_continue_without_an_account() -> None:
    assert "Seguir sin cuenta" in app and "Crear cuenta con tu huella" in app and "Agregar este teléfono" in app
    assert "Guardar en mi cuenta" in app and "Cerrar sesión" in app
