"""Passkey verification with real signatures: accepted when right, each wrong thing rejected on its own."""

import pytest
from authenticator import AT, UP, UV, Authenticator

from trato.adapters.webauthn import (
    NewCredential,
    StoredKey,
    WebAuthnError,
    b64url_decode,
    b64url_encode,
    cbor_decode,
    parse_cose_key,
    verify_assertion,
    verify_registration,
)

ORIGIN, RP = "https://app.example.mx", "app.example.mx"
CHALLENGE = b"c" * 32
CH = b64url_encode(CHALLENGE)


def register(a: Authenticator, **kw: object) -> NewCredential:
    cred = a.create(CH, ORIGIN, RP, **kw)  # type: ignore[arg-type]
    r = cred["response"]
    return verify_registration(
        b64url_decode(r["clientDataJSON"]), b64url_decode(r["attestationObject"]), CHALLENGE, ORIGIN, RP
    )


def login(a: Authenticator, stored: StoredKey, **kw: object) -> int:
    r = a.get(CH, ORIGIN, RP, **kw)["response"]  # type: ignore[arg-type]
    return verify_assertion(
        b64url_decode(r["clientDataJSON"]),
        b64url_decode(r["authenticatorData"]),
        b64url_decode(r["signature"]),
        CHALLENGE,
        ORIGIN,
        RP,
        stored,
    )


def stored_of(a: Authenticator, count: int = 0) -> StoredKey:
    return StoredKey(a.alg, a.cose, count)


@pytest.mark.parametrize("alg", [-7, -257])
def test_registration_and_login_accepted(alg: int) -> None:
    a = Authenticator(alg)
    new = register(a)
    assert (new.credential_id, new.alg, new.cose_key) == (a.credential_id, alg, a.cose)
    assert login(a, StoredKey(new.alg, new.cose_key, new.sign_count)) == 1


def test_registration_rejections() -> None:
    a = Authenticator()
    for kw in (
        {"challenge_in_client": b64url_encode(b"x" * 32)},
        {"origin_in_client": "https://evil.example"},
        {"rp_hash_of": "evil.example"},
        {"flags": UP | AT},
        {"flags": UV | AT},
        {"flags": UP | UV},
        {"fmt": "packed"},
    ):
        with pytest.raises(WebAuthnError):
            register(a, **kw)


@pytest.mark.parametrize("alg", [-7, -257])
def test_login_rejections(alg: int) -> None:
    a = Authenticator(alg)
    stored = stored_of(a)
    for kw in (
        {"challenge_in_client": b64url_encode(b"x" * 32)},
        {"origin_in_client": "https://evil.example"},
        {"rp_hash_of": "evil.example"},
        {"flags": UP},
        {"flags": UV},
        {"tamper": True},
    ):
        with pytest.raises(WebAuthnError):
            login(a, stored, **kw)


def test_another_passkeys_signature_is_rejected() -> None:
    mine, theirs = Authenticator(), Authenticator()
    with pytest.raises(WebAuthnError, match="signature"):
        login(theirs, stored_of(mine))


def test_sign_count_may_not_go_backwards_but_zero_is_allowed() -> None:
    a = Authenticator()
    assert login(a, stored_of(a, 5), count=6) == 6
    with pytest.raises(WebAuthnError, match="sign count"):
        login(a, stored_of(a, 5), count=4)
    with pytest.raises(WebAuthnError, match="sign count"):
        login(a, stored_of(a, 5), count=5)
    assert login(a, stored_of(a, 5), count=0) == 5  # synced passkeys always report 0
    assert login(a, stored_of(a, 0), count=0) == 0


def test_garbage_is_one_error_type() -> None:
    a = Authenticator()
    good = a.get(CH, ORIGIN, RP)["response"]
    for junk in (b"", b"\xff" * 10, b"{}", b"\x9f\x01\xff"):
        with pytest.raises(WebAuthnError):
            verify_registration(junk, junk, CHALLENGE, ORIGIN, RP)
        with pytest.raises(WebAuthnError):
            verify_assertion(junk, b64url_decode(good["authenticatorData"]), b"", CHALLENGE, ORIGIN, RP, stored_of(a))
    with pytest.raises(WebAuthnError):
        cbor_decode(b"\xa1\x01\x01\x01")  # trailing byte
    with pytest.raises(WebAuthnError):
        b64url_decode("***")


def test_a_key_off_the_curve_is_refused() -> None:
    from authenticator import cbor

    with pytest.raises(WebAuthnError, match="curve"):
        parse_cose_key(cbor({1: 2, 3: -7, -1: 1, -2: b"\x01" * 32, -3: b"\x02" * 32}))
