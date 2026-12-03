"""Design system gate: the web app may only use the TratoSeguro manual (`design/`).

`python3 tools/design_system.py gen` writes `web/tokens.css` from `design/tokens.json`.
`python3 tools/design_system.py` (run by `tools/check_py.py`) fails when:
  - `web/tokens.css` is not what `design/tokens.json` generates;
  - a stylesheet in web/ writes a raw color, redefines a token, uses a gradient, a font that is not
    `var(--display)`/`var(--mono)`, or a blurred shadow (manual §3, §5, §7);
  - a script, SVG or page in web/ uses a color that is not in the palette;
  - web/index.html does not load tokens.css before styles.css.
Every message names the manual section and the fix. web/vendor/ is third-party code and is skipped.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
TOKENS = ROOT / "design" / "tokens.json"
WEB = ROOT / "web"
OUT = WEB / "tokens.css"
MANUAL = "design/README.md"
HEX = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
FUNC_COLOR = re.compile(r"\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(")


def _tokens() -> dict[str, Any]:
    return json.loads(TOKENS.read_text(encoding="utf-8"))


def generate() -> str:
    t = _tokens()
    color = t["color"]["tokens"]
    papel: list[str] = []
    noche: list[str] = []
    for c in color:
        papel.append(f"  --{c['name']}: {c['value']['papel']};")
        noche.append(f"  --{c['name']}: {c['value']['noche']};")
    # Manual §3 rule 3: text on color fills is always the papel ink, in both themes.
    ink = next(c["value"]["papel"] for c in color if c["name"] == "tinta")
    papel.append(f"  --sobre-color: {ink};")
    noche.append(f"  --sobre-color: {ink};")
    fixed: list[str] = []
    for group in ("spacing", "radius"):
        fixed += [f"  --{s['name']}: {s['value']};" for s in t[group]["tokens"]]
    for s in t["shadow"]["tokens"]:
        v = s["value"]
        if isinstance(v, dict):
            papel.append(f"  --{s['name']}: {v['papel']};")
            noche.append(f"  --{s['name']}: {v['noche']};")
        else:
            fixed.append(f"  --{s['name']}: {v};")
    fam = t["type"]["families"]
    fixed += [f"  --display: {fam['display']};", f"  --mono: {fam['mono']};"]
    return (
        "/* GENERATED from design/tokens.json by `python3 tools/design_system.py gen`. Do not edit. */\n"
        ":root {\n" + "\n".join(fixed + papel) + "\n}\n"
        '[data-tema="noche"] {\n' + "\n".join(noche) + "\n}\n"
    )


def palette() -> set[str]:
    out: set[str] = set()
    for c in _tokens()["color"]["tokens"]:
        out |= {str(v).upper() for v in c["value"].values()}
    return out


def _token_names() -> set[str]:
    t = _tokens()
    names: set[str] = {str(c["name"]) for c in t["color"]["tokens"]}
    for g in ("spacing", "radius", "shadow"):
        names |= {str(s["name"]) for s in t[g]["tokens"]}
    return names | {"display", "mono", "sobre-color"}


def _files(*suffixes: str) -> list[Path]:
    return sorted(
        p for p in WEB.rglob("*") if p.is_file() and p.suffix in suffixes and "vendor" not in p.relative_to(WEB).parts
    )


def _shadow_blurred(value: str) -> bool:
    for part in value.split(","):
        lengths = re.findall(r"-?\d*\.?\d+(?:px|rem|em)?\b", re.sub(r"var\([^)]*\)", "", part))
        if len(lengths) >= 3 and float(re.sub(r"[a-z]+$", "", lengths[2]) or 0) != 0:
            return True
    return False


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def check() -> list[str]:
    errors: list[str] = []
    if not OUT.exists() or OUT.read_text(encoding="utf-8") != generate():
        errors.append(f"{rel(OUT)}: stale or missing. Run `python3 tools/design_system.py gen`; never edit it by hand.")
    names = _token_names()
    for css in _files(".css"):
        if css == OUT:
            continue
        for n, line in enumerate(css.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{rel(css)}:{n}"
            if HEX.search(line) or FUNC_COLOR.search(line):
                errors.append(f"{where}: raw color. Use a token, e.g. var(--tinta) ({MANUAL} §3).")
            if "gradient(" in line:
                errors.append(f"{where}: gradient. The brand uses flat color only ({MANUAL} §11).")
            for m in re.finditer(r"--([a-z0-9-]+)\s*:", line):
                if m.group(1) in names:
                    errors.append(f"{where}: redefines token --{m.group(1)}. Tokens come only from web/tokens.css.")
            fam = re.search(r"font-family\s*:\s*([^;]+)", line)
            if fam and fam.group(1).strip() not in ("var(--display)", "var(--mono)", "inherit"):
                errors.append(f"{where}: font-family must be var(--display) or var(--mono) ({MANUAL} §5).")
            font = re.search(r"(?<![-\w])font\s*:\s*([^;]+)", line)
            if (
                font
                and "var(--display)" not in font.group(1)
                and "var(--mono)" not in font.group(1)
                and "inherit" not in font.group(1)
            ):
                errors.append(f"{where}: font shorthand must use var(--display) or var(--mono) ({MANUAL} §5).")
            shadow = re.search(r"box-shadow\s*:\s*([^;]+)", line)
            if shadow and _shadow_blurred(shadow.group(1)):
                errors.append(f"{where}: blurred shadow. Use var(--sombra-registro) or none ({MANUAL} §7).")
    allowed = palette()
    for f in _files(".js", ".svg", ".html"):
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for m in HEX.finditer(line):
                if m.group(0).upper() not in allowed:
                    errors.append(f"{rel(f)}:{n}: {m.group(0)} is not a palette color ({MANUAL} §3).")
            if re.search("gradient", line, re.IGNORECASE):
                errors.append(f"{rel(f)}:{n}: gradient. The brand uses flat color only ({MANUAL} §11).")
    index = WEB / "index.html"
    if index.exists():
        html = index.read_text(encoding="utf-8")
        t, s = html.find('href="tokens.css"'), html.find('href="styles.css"')
        if t < 0 or (s >= 0 and s < t):
            errors.append(
                f'{rel(index)}: load tokens.css before styles.css with <link rel="stylesheet" href="tokens.css">.'
            )
    return errors


def main(argv: list[str]) -> int:
    if argv[1:] == ["gen"]:
        OUT.write_text(generate(), encoding="utf-8", newline="\n")
        sys.stdout.write(f"wrote {OUT.relative_to(ROOT).as_posix()}" + "\n")
        return 0
    errors = check()
    for e in errors:
        sys.stdout.write(e + "\n")
    if errors:
        sys.stdout.write(
            f"{len(errors)} design problem(s). The manual is {MANUAL}; tokens are design/tokens.json." + "\n"
        )
        return 1
    sys.stdout.write("design system OK" + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
