"""Round 4 of F-30: a wrong pin is refused at deploy time or shows at once in GET /me. A pin must decode to exactly
32 bytes and re-encode to itself, the error says to copy `fingerprint` and not `id`, and each credential in GET /me
says whether its fingerprint is pinned for the account."""

import base64
import hashlib

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP
from test_email_accounts import call, passkey_proof
from test_mediation import fingerprint, passkey_person

from trato.config import parse_mediators
from trato.handlers import wiring

ACCOUNT = "A" * 22
B64URL = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def real_fingerprint(seed: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(seed.encode()).digest()).rstrip(b"=").decode()


def test_a_real_fingerprint_parses() -> None:
    fp = real_fingerprint("one")
    assert parse_mediators(f"{ACCOUNT}:{fp}") == {ACCOUNT: {fp}}


def test_a_43_character_string_that_is_not_a_canonical_fingerprint_is_refused() -> None:
    fp = real_fingerprint("one")
    # the last character of 43 carries 4 bits, only 2 are data: a typo there gives a string that no hash encodes to
    typos = [fp[:-1] + c for c in B64URL if base64.urlsafe_b64decode(fp[:-1] + c + "=") and c != fp[-1]]
    non_canonical = [
        t for t in typos if base64.urlsafe_b64encode(base64.urlsafe_b64decode(t + "=")).rstrip(b"=").decode() != t
    ]
    assert non_canonical, "the fixture must have non-canonical typos"
    for bad in ("x" * 43, "y" * 43, *non_canonical):
        with pytest.raises(ValueError, match="not a key fingerprint"):
            parse_mediators(f"{ACCOUNT}:{bad}")


def test_the_error_names_the_bad_entry_and_says_to_copy_fingerprint_not_id() -> None:
    entry = f"{ACCOUNT}:{'x' * 43}"
    with pytest.raises(ValueError) as e:
        parse_mediators(f"{ACCOUNT}:{real_fingerprint('ok')},{entry}")
    text = str(e.value)
    assert repr(entry) in text and "fingerprint" in text and "not `id`" in text and "GET /me" in text


def test_me_marks_each_credential_with_its_own_fingerprint_and_whether_it_is_pinned(env: Env) -> None:
    phone, owner = passkey_person(env, "Mediadora")
    second = Authenticator()
    opts = call("POST", "/me/devices/options", {}, session=owner.session)
    cred = second.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    body = {"challengeId": opts["challengeId"], "credential": cred, "proof": passkey_proof(phone)}
    assert call("POST", "/me/devices/verify", body, session=owner.session)["http"] == 200
    found = wiring.get().accounts.get(owner.id)
    assert found is not None and len(found.credentials) == 2
    first, other = found.credentials
    assert fingerprint(first.public_key) != fingerprint(other.public_key)

    def listed() -> list[dict[str, object]]:
        return call("GET", "/me", session=owner.session)["account"]["credentials"]

    assert [c["pinned"] for c in listed()] == [False, False]  # nothing is pinned yet
    wiring.get().mediators = {owner.id: frozenset({fingerprint(other.public_key)})}
    rows = listed()
    assert [(c["id"], c["fingerprint"], c["pinned"]) for c in rows] == [
        (first.id, fingerprint(first.public_key), False),
        (other.id, fingerprint(other.public_key), True),
    ]
    # the credential-id mix-up: an id is as long as a fingerprint, but pinning it marks nothing
    wiring.get().mediators = {owner.id: frozenset({first.id})}
    assert [c["pinned"] for c in listed()] == [False, False]
    # a key pinned for another account is not pinned for this one
    wiring.get().mediators = {"B" * 22: frozenset({fingerprint(first.public_key)})}
    assert [c["pinned"] for c in listed()] == [False, False]
