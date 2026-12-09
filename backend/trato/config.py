"""Deploy-time settings read from the environment. Stdlib and money only, so the CDK app can reuse them."""

from __future__ import annotations

import base64
import hashlib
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
_FINGERPRINT = re.compile(r"[A-Za-z0-9_-]{43}")  # base64url of a SHA-256, no padding


def key_fingerprint(public_key: str) -> str:
    """The pin of a passkey: base64url of the SHA-256 of its stored public key's bytes, 43 characters. A credential
    id is chosen by the authenticator and proves nothing; the key is what only her device can sign with. The ruling
    check, GET /me and POST /dev/mediator all compute it here."""
    raw = base64.b64decode(public_key + "=" * (-len(public_key) % 4), altchars=b"-_", validate=True)
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def _is_fingerprint(text: str) -> bool:
    """Exactly 32 bytes that re-encode to the same text: a typo in the last character, or a string no SHA-256 can
    give, is refused. (A 32-byte credential id has this shape too; GET /me `pinned` catches that one.)"""
    if not _FINGERPRINT.fullmatch(text):
        return False
    raw = base64.urlsafe_b64decode(text + "=")
    return len(raw) == 32 and base64.urlsafe_b64encode(raw).rstrip(b"=").decode() == text


def parse_mediators(raw: str | None) -> dict[str, frozenset[str]]:
    """MEDIATOR_ACCOUNT_IDS (from the CDK context `mediators`): comma-separated `<accountId>:<fingerprint>`, the
    fingerprint being `key_fingerprint` of a passkey. An account may appear with several. Only an assertion by a
    stored passkey of that same account whose fingerprint is pinned can rule, so a key added later by a password or
    a mailbox, even under the same credential id, rules nothing. Empty means nobody can decide a dispute, so new
    deals are signed without dispute rules. A bad entry stops the deploy and the cold start."""
    text = (raw or "").strip()
    if not text:
        return {}
    fix = (
        "set the CDK context mediators (MEDIATOR_ACCOUNT_IDS) to account id and key fingerprint pairs: read "
        "account.id and account.credentials[].fingerprint from GET /me, e.g. -c mediators=<accountId>:<fingerprint>,..."
    )
    pinned: dict[str, set[str]] = {}
    for part in text.split(","):
        one = part.strip()
        account_id, sep, fingerprint = one.partition(":")
        if not sep or not _ACCOUNT_ID.fullmatch(account_id):
            raise ValueError(
                f"MEDIATOR_ACCOUNT_IDS has {one!r}, which is not <accountId>:<fingerprint> with an account id "
                f"of 22 URL-safe characters; {fix}"
            )
        if not _is_fingerprint(fingerprint):
            raise ValueError(
                f"MEDIATOR_ACCOUNT_IDS has {one!r}, whose part after the colon is not a key fingerprint (the "
                f"base64url of 32 bytes, 43 characters, that re-encodes to itself). Copy `fingerprint`, not `id`, "
                f"from account.credentials[] in GET /me; {fix}"
            )
        pinned.setdefault(account_id, set()).add(fingerprint)
    return {account_id: frozenset(ids) for account_id, ids in pinned.items()}


PRIVACY_VERSION = "2026-12"  # the notice the web shows; bump it with the text, and everyone accepts again
_CONTACT_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+")


def parse_contact_email(raw: str | None) -> str | None:
    """The CDK context `contactEmail`: where the privacy notice tells people to send data requests. Optional and
    public (it ships in config.json), so never a secret; a malformed one stops the synth."""
    text = (raw or "").strip()
    if not text:
        return None
    if len(text) > 254 or not _CONTACT_EMAIL.fullmatch(text):
        raise ValueError(f"contactEmail={text!r} is not an email address; e.g. -c contactEmail=datos@example.com")
    return text
