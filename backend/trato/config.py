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
_CREDENTIAL_ID = re.compile(r"[A-Za-z0-9_-]{16,1024}")  # a passkey's credential id, base64url


def parse_mediators(raw: str | None) -> dict[str, frozenset[str]]:
    """MEDIATOR_ACCOUNT_IDS (from the CDK context `mediators`): comma-separated `<accountId>:<credentialId>`. An
    account may appear with several credentials. Only an assertion by a pinned passkey of that same account can
    rule, so a passkey added later by a password or a mailbox rules nothing. Empty means nobody can decide a
    dispute, so new deals are signed without dispute rules. A bad entry stops the deploy and the cold start."""
    text = (raw or "").strip()
    if not text:
        return {}
    fix = (
        "set the CDK context mediators (MEDIATOR_ACCOUNT_IDS) to account id and credential id pairs from "
        "GET /me (account.id and account.credentials[].id), e.g. -c mediators=<accountId>:<credentialId>,..."
    )
    pinned: dict[str, set[str]] = {}
    for part in text.split(","):
        one = part.strip()
        account_id, sep, credential_id = one.partition(":")
        if not sep or not _ACCOUNT_ID.fullmatch(account_id):
            raise ValueError(
                f"MEDIATOR_ACCOUNT_IDS has {one!r}, which is not <accountId>:<credentialId> with an account id "
                f"of 22 URL-safe characters; {fix}"
            )
        if not _CREDENTIAL_ID.fullmatch(credential_id):
            raise ValueError(
                f"MEDIATOR_ACCOUNT_IDS has {one!r}, whose credential id is not base64url of 16 to 1024 "
                f"characters; {fix}"
            )
        pinned.setdefault(account_id, set()).add(credential_id)
    return {account_id: frozenset(ids) for account_id, ids in pinned.items()}
