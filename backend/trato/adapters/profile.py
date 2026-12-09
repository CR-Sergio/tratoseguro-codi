"""Pure checks for the profile of an account (docs/design/accounts.md): legal name, phone, payout CLABE. No I/O.

A CLABE is 18 digits: 3 of bank, 3 of branch, 11 of account, 1 check digit (weights 3, 7, 1 over the first 17). The
check only catches typing mistakes; it does not say the account exists or is the holder's. The full number is
account data: `mask_clabe` is the only form that leaves the backend (the ops report is the one reader of the rest)."""

from __future__ import annotations

import re
import unicodedata

from trato.adapters.spei_banks import SPEI_BANKS

LEGAL_NAME_MIN, LEGAL_NAME_MAX = 2, 120
_SEPARATORS = "'’-"
# Letters by category that draw nothing: the Hangul fillers and the like.
_BLANK = frozenset("\u115f\u1160\u3164\uffa0\u17b4\u17b5\u180e\u2800")
_WEIGHTS = (3, 7, 1)


def normalize_legal_name(raw: object) -> str | None:
    """The name with its whitespace collapsed, or None: 2 to 120 characters, made only of words of letters (accents
    included) joined by single spaces, hyphens or apostrophes."""
    if not isinstance(raw, str):
        return None
    name = unicodedata.normalize("NFC", " ".join(raw.split()))
    if not LEGAL_NAME_MIN <= len(name) <= LEGAL_NAME_MAX:
        return None
    return name if all(_is_word(word) for word in name.split(" ")) else None


def _is_word(word: str) -> bool:
    """Letters only (str.isalpha: no digits of any script, no numerals such as ² ½ Ⅳ ① 〇), no blank fillers, joined by
    single hyphens or apostrophes."""
    parts = re.split(f"[{_SEPARATORS}]", word)
    return all(p.isalpha() and not _BLANK.intersection(p) for p in parts)


def normalize_phone(raw: object) -> str | None:
    """Ten Mexican digits. Spaces, dashes, dots and parentheses are dropped; a leading +52, 0052 or 52 (with the old
    mobile 1 after it) and the old 044 and 045 dialing prefixes are accepted."""
    if not isinstance(raw, str):
        return None
    digits = re.sub(r"[\s\-.()]", "", raw)
    if not (digits.isascii() and digits.removeprefix("+").isdigit()):
        return None
    if len(digits) != 10:
        for prefix in ("+52", "0052", "52"):
            if digits.startswith(prefix):
                digits = digits[len(prefix) :]
                if len(digits) == 11 and digits.startswith("1"):
                    digits = digits[1:]
                break
        else:
            if digits[:3] in ("044", "045"):
                digits = digits[3:]
    return digits if len(digits) == 10 and digits.isdigit() else None


def check_digit(first17: str) -> int:
    total = sum(int(d) * _WEIGHTS[i % 3] % 10 for i, d in enumerate(first17))
    return (10 - total % 10) % 10


def clabe_problem(raw: object) -> str | None:
    """Why this is not a payout CLABE, in words for the person typing it, or None when it is one."""
    if not isinstance(raw, str) or not raw.isdigit() or not raw.isascii():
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
