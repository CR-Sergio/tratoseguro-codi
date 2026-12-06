"""Deploy-time settings read from the environment. Stdlib and money only, so the CDK app can reuse them."""

from __future__ import annotations

from trato.domain.money import MoneyError, Mxn, parse_mxn

CODI_MAX = "8000.00"  # Banxico CoDi guidance; under the MTU default
MIN_CAP = "1.00"


def parse_max_amount(raw: str | None) -> Mxn:
    """MAX_AMOUNT_MXN (from the CDK context `maxAmountMxn`) lowers the per-deal cap for a demo with real money."""
    text = (raw or "").strip() or CODI_MAX
    fix = (
        f"set the CDK context maxAmountMxn (MAX_AMOUNT_MXN) to a value from {MIN_CAP} to {CODI_MAX}, "
        "e.g. -c maxAmountMxn=100"
    )
    try:
        cap = parse_mxn(text)
    except MoneyError as e:
        raise ValueError(f"MAX_AMOUNT_MXN={text!r} is not an amount ({e}); {fix}") from e
    if cap > parse_mxn(CODI_MAX) or cap < parse_mxn(MIN_CAP):
        raise ValueError(f"MAX_AMOUNT_MXN={text!r} is out of range; {fix}")
    return cap
