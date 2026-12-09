"""Pure checks for the profile of an account (docs/design/accounts.md): legal name, phone, payout CLABE. No I/O.

A CLABE is 18 digits: 3 of bank, 3 of branch, 11 of account, 1 check digit (weights 3, 7, 1 over the first 17). The
check only catches typing mistakes; it does not say the account exists or is the holder's. The full number is
account data: `mask_clabe` is the only form that leaves the backend (the ops report is the one reader of the rest)."""

from __future__ import annotations

import re
import unicodedata

LEGAL_NAME_MIN, LEGAL_NAME_MAX = 2, 120
_NAME_PART = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*")
_WEIGHTS = (3, 7, 1)

SPEI_BANKS: dict[str, str] = {
    "002": "Banamex",
    "012": "BBVA México",
    "014": "Santander",
    "021": "HSBC",
    "030": "BanBajío",
    "036": "Inbursa",
    "042": "Mifel",
    "044": "Scotiabank",
    "058": "Banregio",
    "059": "Invex",
    "062": "Afirme",
    "072": "Banorte",
    "127": "Banco Azteca",
    "130": "Compartamos",
    "137": "BanCoppel",
    "138": "Ualá",
    "145": "BBASE",
    "638": "Nu México",
    "646": "STP",
    "684": "Transfer",
    "721": "Albo",
    "722": "Mercado Pago",
    "728": "Spin by OXXO",
}


def normalize_legal_name(raw: object) -> str | None:
    """The name with its whitespace collapsed, or None: 2 to 120 characters, made only of words of letters (accents
    included) joined by single spaces, hyphens or apostrophes."""
    if not isinstance(raw, str):
        return None
    name = unicodedata.normalize("NFC", " ".join(raw.split()))
    if not LEGAL_NAME_MIN <= len(name) <= LEGAL_NAME_MAX:
        return None
    return name if all(_NAME_PART.fullmatch(word) for word in name.split(" ")) else None


def normalize_phone(raw: object) -> str | None:
    """Ten Mexican digits. Spaces, dashes, dots and parentheses are dropped; a leading +52 or 52 is accepted."""
    if not isinstance(raw, str):
        return None
    digits = re.sub(r"[\s\-.()]", "", raw)
    if digits.startswith("+52"):
        digits = digits[3:]
    elif len(digits) == 12 and digits.startswith("52"):
        digits = digits[2:]
    return digits if re.fullmatch(r"[0-9]{10}", digits) and digits.isascii() else None


def check_digit(first17: str) -> int:
    total = sum(int(d) * _WEIGHTS[i % 3] % 10 for i, d in enumerate(first17))
    return (10 - total % 10) % 10


def clabe_problem(raw: object) -> str | None:
    """Why this is not a payout CLABE, in words for the person typing it, or None when it is one."""
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]+", raw) or not raw.isascii():
        return "La CLABE son 18 números, sin espacios ni letras."
    if len(raw) != 18:
        return f"La CLABE debe tener 18 números y esta tiene {len(raw)}."
    if raw[:3] not in SPEI_BANKS:
        return "No reconocemos el banco de esa CLABE. Revisa los primeros 3 números."
    if check_digit(raw[:17]) != int(raw[17]):
        return "El último número de la CLABE no cuadra. Revísala."
    return None


def mask_clabe(clabe: str) -> dict[str, str]:
    """The only shape of a CLABE that may leave the backend: the bank's name and the last 4 digits."""
    return {"bank": SPEI_BANKS.get(clabe[:3], "Banco"), "last4": clabe[-4:]}
