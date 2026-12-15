"""One value of a contract form: its spec and its parser. Pure; dates are plain arithmetic (no datetime)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, assert_never

Kind = Literal["TEXT", "CHOICE", "INT", "DATE", "TIME", "IMEI_OR_SERIAL", "SERIAL"]
Value = str | int

_DATE = re.compile(r"([0-9]{4})-([0-9]{2})-([0-9]{2})")
_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_IMEI = re.compile(r"[0-9]{15}")
_SERIAL = re.compile(r"[A-Z0-9]{4,30}")
_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
MONTHS = [
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
]


@dataclass(frozen=True, slots=True)
class FieldSpec:
    key: str
    label: str
    kind: Kind
    required: bool = False
    max_len: int = 0
    low: int = 0
    high: int = 0
    default: int | None = None
    options: tuple[tuple[str, str], ...] = ()  # (value, label)
    help: str = ""


@dataclass(frozen=True, slots=True)
class Bounds:
    today: str  # YYYY-MM-DD, Mexico City time
    meet_by: str  # the last day a meeting may be set


# Unicode "default ignorable" characters, the Hangul fillers and the blank Braille cell: they print as nothing.
INVISIBLE = re.compile(
    "[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u2800\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]"
)


_DOMAIN = re.compile(r"[^\W_]\.[^\W\d_]{2}")  # a letter or digit, a dot, two letters: pago.mx, bit.ly, wa.me
_EMAIL = re.compile(r"[^\s@]@[^\s@]")


# What a browser or a mail app reads as the ASCII it looks like: the full-width block and the other dots.
_FOLD = {0xFF01 + i: 0x21 + i for i in range(94)} | dict.fromkeys((0x3002, 0xFF61, 0xFE52, 0x2024), ord("."))


def has_link(text: str) -> bool:
    """A scheme, a `www.`, an email address or a domain-like word, however it is spelled: full-width characters,
    ideographic dots, invisible joiners and spaces inside the scheme do not hide one."""
    folded = INVISIBLE.sub("", text).translate(_FOLD).casefold()
    squashed = "".join(folded.split())
    return (
        any(mark in squashed for mark in ("http", "://", "www.", "mailto:"))
        or _EMAIL.search(folded) is not None
        or _DOMAIN.search(folded) is not None
    )


def clean_text(raw: object, max_len: int) -> tuple[str | None, str | None]:
    """(text, error). Trimmed, inner whitespace collapsed; printable characters only; no link."""
    if not isinstance(raw, str):
        return None, "NOT_TEXT"
    if any(not c.isprintable() and not c.isspace() for c in raw) or INVISIBLE.search(raw) or "<" in raw or ">" in raw:
        return None, "NOT_TEXT"
    text = " ".join(raw.split())
    if len(text) > max_len:
        return None, "TOO_LONG"
    if has_link(text) or has_link(text + "."):  # the clause that holds the text ends it with a dot
        return None, "HAS_LINK"
    return text, None


def _is_missing(raw: object) -> bool:
    return raw is None or (isinstance(raw, str) and not raw.strip())


def valid_date(text: str) -> bool:
    m = _DATE.fullmatch(text)
    if m is None:
        return False
    y, mo, d = int(m[1]), int(m[2]), int(m[3])
    if not 1 <= mo <= 12 or y < 1:
        return False
    leap = y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)
    return 1 <= d <= _MONTH_DAYS[mo - 1] + (1 if mo == 2 and leap else 0)


def long_date(text: str) -> str:
    y, mo, d = text.split("-")
    return f"{int(d)} de {MONTHS[int(mo) - 1]} de {int(y)}"


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            n -= 9 if n > 9 else 0
        total += n
    return total % 10 == 0


def parse_field(spec: FieldSpec, raw: object, bounds: Bounds) -> tuple[Value | None, str | None]:
    """(value, error code). A missing value is (default, None) when optional and (None, REQUIRED) otherwise."""
    if _is_missing(raw):
        if spec.required:
            return None, "REQUIRED"
        return spec.default, None
    match spec.kind:
        case "TEXT":
            return clean_text(raw, spec.max_len)
        case "CHOICE":
            if isinstance(raw, str) and raw in (v for v, _ in spec.options):
                return raw, None
            return None, "NOT_AN_OPTION"
        case "INT":
            if not isinstance(raw, int) or isinstance(raw, bool):
                return None, "NOT_A_NUMBER"
            return (raw, None) if spec.low <= raw <= spec.high else (None, "OUT_OF_RANGE")
        case "DATE":
            if not isinstance(raw, str) or not valid_date(raw):
                return None, "BAD_DATE"
            last = bounds.meet_by if spec.key == "meet_date" else None
            if raw < bounds.today or (last is not None and raw > last):
                return None, "OUT_OF_RANGE"
            return raw, None
        case "TIME":
            return (raw, None) if isinstance(raw, str) and _TIME.fullmatch(raw) else (None, "BAD_TIME")
        case "IMEI_OR_SERIAL" | "SERIAL":
            code = _serial(raw, spec.kind == "IMEI_OR_SERIAL")
            return (code[0], None) if code[1] is None else (None, code[1])
        case _:
            assert_never(spec.kind)


def _serial(raw: object, allow_imei: bool) -> tuple[str, None] | tuple[None, str]:
    text = str(raw).replace(" ", "").replace("-", "").upper() if isinstance(raw, str) else ""
    if allow_imei and _IMEI.fullmatch(text):
        return (text, None) if _luhn(text) else (None, "IMEI_CHECK")
    return (text, None) if _SERIAL.fullmatch(text) else (None, "BAD_SERIAL")
