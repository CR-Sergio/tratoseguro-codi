"""The installable shell: manifest, icons, service worker precache and the page that links them."""

import json
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "web"
TOKENS = json.loads((WEB.parent / "design" / "tokens.json").read_text())
COLORS = {v.upper() for t in TOKENS["color"]["tokens"] for v in t["value"].values()}
MANIFEST = json.loads((WEB / "manifest.webmanifest").read_text())
SW = (WEB / "sw.js").read_text()


def precached() -> list[str]:
    block = re.search(r"const SHELL = \[(.*?)\];", SW, re.S)
    assert block, "sw.js must declare const SHELL"
    return re.findall(r'"([^"]+)"', block.group(1))


def test_manifest_has_what_install_needs() -> None:
    assert MANIFEST["name"] and MANIFEST["short_name"] and MANIFEST["start_url"]
    assert MANIFEST["display"] == "standalone"
    sizes = {(i["sizes"], i.get("purpose", "any")) for i in MANIFEST["icons"]}
    assert {("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes


def test_manifest_colors_are_design_tokens() -> None:
    for key in ("theme_color", "background_color"):
        assert MANIFEST[key].upper() in COLORS


def test_every_icon_exists() -> None:
    for icon in MANIFEST["icons"]:
        assert (WEB / icon["src"]).is_file(), icon["src"]


def test_every_precached_path_exists_and_none_is_an_api_path() -> None:
    paths = precached()
    assert paths, "the shell precaches something"
    for p in paths:
        if p != "./":
            assert (WEB / p).is_file(), p
        assert not re.match(r"^\.?/?(deals|dev|webhooks)", p), p
    assert {"index.html", "app.js", "api.js", "styles.css", "tokens.css", "vendor/qrcode.js"} <= set(paths)


def test_service_worker_never_caches_the_api_and_versions_its_cache() -> None:
    assert re.search(r"const CACHE = `tratoseguro-\$\{VERSION\}`", SW)
    assert '"/deals"' in SW and '"/dev"' in SW


def test_index_links_the_manifest_and_app_registers_the_worker() -> None:
    html = (WEB / "index.html").read_text()
    assert '<link rel="manifest" href="manifest.webmanifest">' in html
    assert 'register("sw.js")' in (WEB / "app.js").read_text()
