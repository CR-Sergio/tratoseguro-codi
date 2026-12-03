"""The installable shell: manifest, icons, service worker and the link from index.html."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
manifest = json.loads((WEB / "manifest.webmanifest").read_text())
sw = (WEB / "sw.js").read_text()


def token_colors() -> set[str]:
    found: set[str] = set()
    for t in json.loads((ROOT / "design" / "tokens.json").read_text())["color"]["tokens"]:
        v = t["value"]
        found.update(x.upper() for x in (v.values() if isinstance(v, dict) else [v]) if isinstance(x, str))
    return found


def test_manifest_has_what_installation_needs() -> None:
    for key in ("name", "short_name", "start_url", "icons", "background_color", "theme_color"):
        assert manifest.get(key), key
    assert manifest["display"] == "standalone"


def test_manifest_colors_come_from_the_design_tokens() -> None:
    colors = token_colors()
    assert manifest["background_color"].upper() in colors
    assert manifest["theme_color"].upper() in colors


def test_manifest_icons_exist_with_192_512_and_maskable() -> None:
    icons = manifest["icons"]
    for icon in icons:
        assert (WEB / icon["src"]).is_file(), icon["src"]
    sizes = {i["sizes"] for i in icons}
    assert {"192x192", "512x512"} <= sizes
    assert any("maskable" in i.get("purpose", "") for i in icons)


def shell_paths() -> list[str]:
    block = re.search(r"const SHELL = \[(.*?)\];", sw, re.S)
    assert block, "sw.js must declare const SHELL"
    return re.findall(r'"([^"]+)"', block.group(1))


def test_every_precached_path_exists() -> None:
    paths = shell_paths()
    assert "index.html" in paths and "app.js" in paths and "vendor/qrcode.js" in paths
    for p in paths:
        assert (WEB / (p if p != "./" else "index.html")).is_file(), p


def test_service_worker_never_precaches_or_serves_api_from_cache() -> None:
    for p in shell_paths():
        assert not re.search(r"deals|dev/|config\.json", p), p
    assert re.search(r"LIVE\s*=.*deals\|dev.*config", sw)
    assert "VERSION" in sw and "CACHE = `" in sw


def test_index_links_manifest_and_app_registers_worker() -> None:
    html = (WEB / "index.html").read_text()
    assert '<link rel="manifest" href="manifest.webmanifest">' in html
    assert 'register("sw.js")' in (WEB / "app.js").read_text()


def test_every_referenced_asset_is_precached_or_excluded() -> None:
    sources = [WEB / n for n in ("index.html", "app.js", "styles.css", "manifest.webmanifest")]
    referenced = {m for f in sources for m in re.findall(r"assets/[A-Za-z0-9_-]+\.(?:svg|png)", f.read_text())}
    assert "assets/icono-maskable-512.png" in referenced
    intentionally_excluded: set[str] = set()
    missing = referenced - set(shell_paths()) - intentionally_excluded
    assert not missing, f"add to SHELL in web/sw.js: {sorted(missing)}"
