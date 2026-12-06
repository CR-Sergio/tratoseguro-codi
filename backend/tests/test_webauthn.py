"""Passkey verification with real signatures: accepted when right, each wrong thing rejected on its own."""

import hashlib

import pytest
from authenticator import AT, UP, UV, Authenticator, cbor
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from trato.adapters.webauthn import (
    EcKey,
    NewCredential,
    RsaKey,
    StoredKey,
    WebAuthnError,
    b64url_decode,
    b64url_encode,
    cbor_decode,
    parse_cose_key,
    verify_assertion,
    verify_registration,
    verify_signature,
)

_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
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
    with pytest.raises(WebAuthnError, match="sign count"):
        login(a, stored_of(a, 5), count=0)  # back to 0 from a nonzero count is a clone signal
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
    with pytest.raises(WebAuthnError, match="curve"):
        parse_cose_key(cbor({1: 2, 3: -7, -1: 1, -2: b"\x01" * 32, -3: b"\x02" * 32}))


# ---- one test per check, so that deleting the check fails a test ----


def test_a_deeply_nested_client_data_is_a_webauthn_error_not_a_crash() -> None:
    a = Authenticator()
    nested = b"[" * 200_000 + b"]" * 200_000
    with pytest.raises(WebAuthnError, match="not JSON"):
        verify_assertion(
            nested,
            a.get(CH, ORIGIN, RP)["response"]["authenticatorData"].encode(),
            b"",
            CHALLENGE,
            ORIGIN,
            RP,
            stored_of(a),
        )


def test_cross_origin_ceremonies_are_refused() -> None:
    a = Authenticator()
    with pytest.raises(WebAuthnError, match="cross-origin"):
        login(a, stored_of(a), client_extra={"crossOrigin": True})
    with pytest.raises(WebAuthnError, match="cross-origin"):
        register(a, client_extra={"crossOrigin": True})


def test_the_ceremony_type_must_match() -> None:
    a = Authenticator()
    with pytest.raises(WebAuthnError, match="ceremony type"):
        login(a, stored_of(a), client_extra={"type": "webauthn.create"})
    with pytest.raises(WebAuthnError, match="ceremony type"):
        register(a, client_extra={"type": "webauthn.get"})


def test_the_stored_algorithm_must_match_the_stored_key() -> None:
    a = Authenticator(-7)
    with pytest.raises(WebAuthnError, match="algorithm"):
        login(a, StoredKey(-257, a.cose, 0))


def _ec_key_and_signature() -> tuple[EcKey, bytes, int, int]:
    a = Authenticator(-7)
    message = b"hello"
    der = a.key.sign(message, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der)
    _, key = parse_cose_key(a.cose)
    assert isinstance(key, EcKey)
    return key, message, r, s


def _der(r: int, s: int) -> bytes:
    def integer(v: int) -> bytes:
        raw = v.to_bytes(max(1, (v.bit_length() + 7) // 8), "big")
        raw = b"\x00" + raw if raw[0] & 0x80 else raw
        return b"\x02" + bytes([len(raw)]) + raw

    body = integer(r) + integer(s)
    return b"\x30" + bytes([len(body)]) + body


def test_ecdsa_accepts_the_real_signature_and_refuses_s_out_of_range() -> None:
    key, message, r, s = _ec_key_and_signature()
    assert verify_signature(key, message, _der(r, s)) is True
    assert verify_signature(key, message, _der(r, s + _N)) is False  # same signature, malleable encoding
    assert verify_signature(key, message, _der(r, 0)) is False
    assert verify_signature(key, message, _der(r, _N)) is False


def test_ecdsa_refuses_r_out_of_range() -> None:
    key, message, _, s = _ec_key_and_signature()
    assert verify_signature(key, message, _der(0, s)) is False
    assert verify_signature(key, message, _der(_N, s)) is False
    assert verify_signature(key, message, _der(_N + 1, s)) is False


def _rsa_key_and_signer() -> tuple[RsaKey, Authenticator]:
    a = Authenticator(-257)
    _, key = parse_cose_key(a.cose)
    assert isinstance(key, RsaKey)
    return key, a


def test_rsa_signature_value_must_be_below_the_modulus() -> None:
    key, a = _rsa_key_and_signer()
    k = 256
    for i in range(200):  # a second encoding s + n exists only while it still fits in k bytes
        message = f"m{i}".encode()
        sig = a.key.sign(message, padding.PKCS1v15(), hashes.SHA256())
        s = int.from_bytes(sig, "big")
        if s + key.n < 1 << (8 * k):
            assert verify_signature(key, message, sig) is True
            assert verify_signature(key, message, (s + key.n).to_bytes(k, "big")) is False
            return
    pytest.fail("no signature small enough to add the modulus to")


def test_rsa_padding_is_compared_whole_not_by_prefix_and_suffix() -> None:
    key, a = _rsa_key_and_signer()
    message, k = b"hello", 256
    tail = bytes.fromhex("3031300d060960864801650304020105000420") + hashlib.sha256(message).digest()
    good = b"\x00\x01" + b"\xff" * (k - len(tail) - 3) + b"\x00" + tail
    bad = b"\x00\x01" + b"\xff" * 10 + b"\x00" * (k - len(tail) - 13) + b"\x00" + tail  # right ends, wrong middle
    d = a.key.private_numbers().d

    def sign_raw(em: bytes) -> bytes:
        return pow(int.from_bytes(em, "big"), d, key.n).to_bytes(k, "big")

    assert verify_signature(key, message, sign_raw(good)) is True
    assert verify_signature(key, message, sign_raw(bad)) is False


def test_rsa_keys_under_2048_bits_are_refused() -> None:
    small = (1 << 2046) | 1  # 2047 bits
    ok = (1 << 2047) | 1
    for n, accepted in ((small, False), (ok, True)):
        cose = cbor({1: 3, 3: -257, -1: n.to_bytes(256, "big").lstrip(b"\x00"), -2: (65537).to_bytes(3, "big")})
        if accepted:
            assert parse_cose_key(cose)[0] == -257
        else:
            with pytest.raises(WebAuthnError, match="RSA modulus"):
                parse_cose_key(cose)


def test_cbor_duplicate_map_keys_are_refused() -> None:
    with pytest.raises(WebAuthnError, match="duplicate"):
        cbor_decode(bytes.fromhex("a201010102"))  # {1: 1, 1: 2}
    assert cbor_decode(bytes.fromhex("a201010202")) == {1: 1, 2: 2}


def test_cbor_depth_is_limited() -> None:
    assert cbor_decode(b"\x81" * 8 + b"\x00") is not None
    with pytest.raises(WebAuthnError, match="too deep"):
        cbor_decode(b"\x81" * 50 + b"\x00")
    with pytest.raises(WebAuthnError, match="too deep"):
        cbor_decode(b"\x81" * 200_000 + b"\x00")
