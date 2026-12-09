"""Money is integer centavos of MXN. A float never holds money: parse pey JSON with Decimal."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal


class MoneyError(ValueError):
    pass


@dataclass(frozen=True, slots=True, order=True)
class Mxn:
    centavos: int

    def __add__(self, other: Mxn) -> Mxn:
        return Mxn(self.centavos + other.centavos)

    def __sub__(self, other: Mxn) -> Mxn:
        return Mxn(self.centavos - other.centavos)

    def __neg__(self) -> Mxn:
        return Mxn(-self.centavos)


ZERO = Mxn(0)

MAX_DIGITS = 28  # the default Decimal context rounds past this, silently
_DECIMAL_STRING = re.compile(r"^-?\d{1,9}(\.\d{1,2})?$")


def mxn_from_decimal(value: Decimal) -> Mxn:
    if not value.is_finite():
        raise MoneyError(f"{value} is not a finite amount")
    if len(value.as_tuple().digits) > MAX_DIGITS or value.adjusted() >= MAX_DIGITS:
        raise MoneyError("amount has more than 28 significant digits")
    cents = value * 100
    if cents != cents.to_integral_value():
        raise MoneyError(f"{value} has more than two decimals")
    return Mxn(int(cents))


def parse_mxn(text: str) -> Mxn:
    """API amounts are decimal strings such as "1500.00" (design Q9)."""
    if not _DECIMAL_STRING.match(text):
        raise MoneyError(f"'{text}' is not a decimal amount like 1500.00")
    return mxn_from_decimal(Decimal(text))


def to_decimal(amount: Mxn) -> Decimal:
    return Decimal(amount.centavos).scaleb(-2)


def to_decimal_string(amount: Mxn) -> str:
    sign = "-" if amount.centavos < 0 else ""
    pesos, cents = divmod(abs(amount.centavos), 100)
    return f"{sign}{pesos}.{cents:02d}"


def format_mxn(amount: Mxn) -> str:
    """The amount as people read it: $9,000.00."""
    pesos, cents = divmod(amount.centavos, 100)
    return f"${pesos:,}.{cents:02d}"
