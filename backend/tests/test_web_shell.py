"""The installable shell: manifest fields and colors, icons, what the service worker precaches."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"


def manifest() -> dict[str, object]:
    return json.loads((WEB / "manifest.webmanifest").read_text(encoding="utf-8"))


def palette() -> set[str]:
    tokens = json.loads((ROOT / "design" / "tokens.json").read_text(encoding="utf-8"))
    return {v.upper() for c in tokens["color"]["tokens"] for v in c["value"].values()}


def test_manifest_has_the_fields_a_phone_needs_to_install() -> None:
    m = manifest()
    for field in ("name", "short_name", "start_url", "display", "theme_color", "background_color", "icons"):
        assert m.get(field), field
    assert m["display"] == "standalone"
    icons = m["icons"]
    assert isinstance(icons, list)
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in icons}
    assert ("192x192", "any") in sizes and ("512x512", "any") in sizes and ("512x512", "maskable") in sizes


def test_manifest_colors_come_from_the_design_tokens() -> None:
    m = manifest()
    assert str(m["theme_color"]).upper() in palette()
    assert str(m["background_color"]).upper() in palette()


def test_every_manifest_icon_exists_and_is_a_png() -> None:
    icons = manifest()["icons"]
    assert isinstance(icons, list)
    for icon in icons:
        f = WEB / icon["src"]
        assert f.is_file(), icon["src"]
        assert f.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n", icon["src"]


def shell() -> list[str]:
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block, "sw.js must declare `const SHELL = [...]`"
    return re.findall(r'"([^"]+)"', block.group(1))


def test_every_precached_path_exists_under_web() -> None:
    paths = shell()
    assert "index.html" in paths and "app.js" in paths and "vendor/qrcode.js" in paths
    for p in paths:
        assert (WEB / (p if p != "./" else "index.html")).is_file(), p


def test_service_worker_never_precaches_or_caches_the_api() -> None:
    for p in shell():
        assert not re.match(r"^\.?/?(deals|dev|webhooks)\b", p) and "config.json" not in p, p
    sw = (WEB / "sw.js").read_text(encoding="utf-8")
    assert '"/deals"' in sw and '"/dev"' in sw, "fetch handler must leave the API to the network"


def test_precache_covers_every_asset_the_app_uses() -> None:
    cached = set(shell())
    for f in (WEB / "assets").iterdir():
        assert f"assets/{f.name}" in cached, f"{f.name} is not precached; offline the app would lose it"


def test_index_links_manifest_and_registers_the_service_worker() -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert re.search(r'<link rel="manifest" href="manifest\.webmanifest">', html)
    assert 'name="viewport"' in html and "viewport-fit=cover" in html
    assert 'serviceWorker.register("sw.js")' in (WEB / "app.js").read_text(encoding="utf-8")
