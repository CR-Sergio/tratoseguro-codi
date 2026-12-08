"""Deploy-time settings read from the environment. Stdlib and money only, so the CDK app can reuse them."""

from __future__ import annotations

import re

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


_ACCOUNT_ID = re.compile(r"[A-Za-z0-9_-]{22}")  # secrets.token_urlsafe(16), how the app makes account ids


def parse_mediators(raw: str | None) -> frozenset[str]:
    """MEDIATOR_ACCOUNT_IDS (from the CDK context `mediators`): comma-separated account ids. Empty means nobody can
    decide a dispute, so new deals are signed without dispute rules. A bad id stops the deploy and the cold start."""
    text = (raw or "").strip()
    if not text:
        return frozenset()
    fix = (
        "set the CDK context mediators (MEDIATOR_ACCOUNT_IDS) to account ids from GET /me (account.id), "
        "separated by commas, e.g. -c mediators=<id>,<id>"
    )
    ids = [part.strip() for part in text.split(",")]
    for one in ids:
        if not _ACCOUNT_ID.fullmatch(one):
            raise ValueError(
                f"MEDIATOR_ACCOUNT_IDS has {one!r}, which is not an account id (22 URL-safe characters); {fix}"
            )
    return frozenset(ids)
