"""WebAuthn verification in the standard library: no passkey dependency, no new AWS service.

Raw browser input is parsed here, once, into typed values; anything malformed raises `WebAuthnError`
with a reason. Supported: ES256 (alg -7, ECDSA P-256 over SHA-256, DER signature) and RS256 (alg -257,
PKCS#1 v1.5), attestation format `none` only, a CBOR subset (definite-length ints, byte and text
strings, arrays, maps). User presence and user verification are both required."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
from dataclasses import dataclass
from typing import Any, Literal

ES256, RS256 = -7, -257
ALGS = (ES256, RS256)

FLAG_UP, FLAG_UV, FLAG_AT = 0x01, 0x04, 0x40


class WebAuthnError(Exception):
    """Any reason a passkey ceremony is refused. `reason` is safe to show the caller."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def b64url_decode(text: object) -> bytes:
    if not isinstance(text, str) or not text:
        raise WebAuthnError("expected a base64url string")
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except ValueError as e:  # binascii.Error is a ValueError
        raise WebAuthnError("not base64url") from e


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


# ---- CBOR subset ----

_MAX_DEPTH = 8


def _cbor(data: bytes, pos: int, depth: int) -> tuple[Any, int]:
    if depth > _MAX_DEPTH:
        raise WebAuthnError("cbor nested too deep")
    if pos >= len(data):
        raise WebAuthnError("cbor truncated")
    major, info = data[pos] >> 5, data[pos] & 0x1F
    pos += 1
    if info < 24:
        arg = info
    elif info in (24, 25, 26, 27):
        size = 1 << (info - 24)
        if pos + size > len(data):
            raise WebAuthnError("cbor truncated")
        arg = int.from_bytes(data[pos : pos + size], "big")
        pos += size
    else:
        raise WebAuthnError("cbor: indefinite lengths and reserved values are not supported")
    match major:
        case 0:
            return arg, pos
        case 1:
            return -1 - arg, pos
        case 2 | 3:
            if pos + arg > len(data):
                raise WebAuthnError("cbor truncated")
            raw = data[pos : pos + arg]
            if major == 2:
                return bytes(raw), pos + arg
            try:
                return raw.decode(), pos + arg
            except UnicodeDecodeError as e:
                raise WebAuthnError("cbor text is not utf-8") from e
        case 4:
            if arg > len(data):
                raise WebAuthnError("cbor array too long")
            items: list[Any] = []
            for _ in range(arg):
                item, pos = _cbor(data, pos, depth + 1)
                items.append(item)
            return items, pos
        case 5:
            if arg > len(data):
                raise WebAuthnError("cbor map too long")
            out: dict[Any, Any] = {}
            for _ in range(arg):
                key, pos = _cbor(data, pos, depth + 1)
                if not isinstance(key, int | str | bytes):
                    raise WebAuthnError("cbor map key type not supported")
                if key in out:
                    raise WebAuthnError("cbor map has a duplicate key")
                out[key], pos = _cbor(data, pos, depth + 1)
            return out, pos
        case _:
            raise WebAuthnError("cbor type not supported")


def cbor_decode(data: bytes) -> Any:
    value, end = _cbor(data, 0, 0)
    if end != len(data):
        raise WebAuthnError("cbor has trailing bytes")
    return value


# ---- public keys ----

# NIST P-256
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_G = (
    0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
    0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5,
)
_Point = tuple[int, int] | None


def _add(a: _Point, b: _Point) -> _Point:
    if a is None:
        return b
    if b is None:
        return a
    (x1, y1), (x2, y2) = a, b
    if x1 == x2:
        if (y1 + y2) % _P == 0:
            return None
        lam = (3 * x1 * x1 - 3) * pow(2 * y1, -1, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    return x3, (lam * (x1 - x3) - y1) % _P


def _mul(k: int, point: _Point) -> _Point:
    result: _Point = None
    while k:
        if k & 1:
            result = _add(result, point)
        point = _add(point, point)
        k >>= 1
    return result


@dataclass(frozen=True, slots=True)
class EcKey:
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class RsaKey:
    n: int
    e: int


PublicKey = EcKey | RsaKey


def parse_cose_key(raw: bytes) -> tuple[int, PublicKey]:
    """A COSE_Key for ES256 or RS256, validated: the EC point is on the curve, the RSA modulus >= 2048 bits."""
    cose = cbor_decode(raw)
    if not isinstance(cose, dict):
        raise WebAuthnError("public key is not a COSE map")
    alg = cose.get(3)
    if alg == ES256:
        x, y = cose.get(-2), cose.get(-3)
        if cose.get(1) != 2 or cose.get(-1) != 1 or not isinstance(x, bytes) or not isinstance(y, bytes):
            raise WebAuthnError("not a P-256 key")
        if len(x) != 32 or len(y) != 32:
            raise WebAuthnError("P-256 coordinates must be 32 bytes")
        xi, yi = int.from_bytes(x, "big"), int.from_bytes(y, "big")
        if xi >= _P or yi >= _P or (yi * yi - (xi**3 - 3 * xi + _B)) % _P != 0:
            raise WebAuthnError("public key is not on the P-256 curve")
        return ES256, EcKey(xi, yi)
    if alg == RS256:
        n, e = cose.get(-1), cose.get(-2)
        if cose.get(1) != 3 or not isinstance(n, bytes) or not isinstance(e, bytes):
            raise WebAuthnError("not an RSA key")
        ni, ei = int.from_bytes(n, "big"), int.from_bytes(e, "big")
        if ni.bit_length() < 2048 or ni.bit_length() > 8192 or ni % 2 == 0:
            raise WebAuthnError("RSA modulus must be 2048 to 8192 bits and odd")
        if ei < 3 or ei % 2 == 0 or ei.bit_length() > 32:
            raise WebAuthnError("RSA exponent is not acceptable")
        return RS256, RsaKey(ni, ei)
    raise WebAuthnError("algorithm not supported (use ES256 or RS256)")


def _der_int(der: bytes, pos: int) -> tuple[int, int]:
    if pos + 2 > len(der) or der[pos] != 0x02:
        raise WebAuthnError("bad signature encoding")
    size = der[pos + 1]
    if size == 0 or size >= 0x80 or pos + 2 + size > len(der):
        raise WebAuthnError("bad signature encoding")
    raw = der[pos + 2 : pos + 2 + size]
    if raw[0] & 0x80 or (size > 1 and raw[0] == 0 and not raw[1] & 0x80):
        raise WebAuthnError("bad signature encoding")
    return int.from_bytes(raw, "big"), pos + 2 + size


def _ecdsa_ok(key: EcKey, message: bytes, der: bytes) -> bool:
    if len(der) < 8 or der[0] != 0x30 or der[1] >= 0x80 or der[1] != len(der) - 2:
        raise WebAuthnError("bad signature encoding")
    r, pos = _der_int(der, 2)
    s, pos = _der_int(der, pos)
    if pos != len(der):
        raise WebAuthnError("bad signature encoding")
    if not (1 <= r < _N and 1 <= s < _N):
        return False
    z = int.from_bytes(hashlib.sha256(message).digest(), "big")
    w = pow(s, -1, _N)
    point = _add(_mul(z * w % _N, _G), _mul(r * w % _N, (key.x, key.y)))
    return point is not None and point[0] % _N == r


_SHA256_DIGEST_INFO = bytes.fromhex("3031300d060960864801650304020105000420")


def _rsa_ok(key: RsaKey, message: bytes, signature: bytes) -> bool:
    k = (key.n.bit_length() + 7) // 8
    if len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= key.n:
        return False
    em = pow(s, key.e, key.n).to_bytes(k, "big")
    tail = _SHA256_DIGEST_INFO + hashlib.sha256(message).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(tail) - 3) + b"\x00" + tail
    return hmac.compare_digest(em, expected)


def verify_signature(key: PublicKey, message: bytes, signature: bytes) -> bool:
    match key:
        case EcKey():
            return _ecdsa_ok(key, message, signature)
        case RsaKey():
            return _rsa_ok(key, message, signature)


# ---- ceremony inputs ----


@dataclass(frozen=True, slots=True)
class AttestedCredential:
    credential_id: bytes
    cose_key: bytes


@dataclass(frozen=True, slots=True)
class AuthData:
    rp_id_hash: bytes
    flags: int
    sign_count: int
    credential: AttestedCredential | None


def parse_auth_data(raw: bytes) -> AuthData:
    if len(raw) < 37:
        raise WebAuthnError("authenticatorData too short")
    rp_hash, flags, count = raw[:32], raw[32], struct.unpack(">I", raw[33:37])[0]
    credential = None
    if flags & FLAG_AT:
        if len(raw) < 55:
            raise WebAuthnError("attested credential data truncated")
        id_len = struct.unpack(">H", raw[53:55])[0]
        if id_len == 0 or id_len > 1023 or len(raw) < 55 + id_len:
            raise WebAuthnError("credential id has a bad length")
        cred_id = raw[55 : 55 + id_len]
        _, end = _cbor(raw, 55 + id_len, 0)  # find where the COSE key ends; extensions may follow
        credential = AttestedCredential(cred_id, raw[55 + id_len : end])
    return AuthData(rp_hash, flags, count, credential)


def _client_data(raw: bytes, kind: Literal["webauthn.create", "webauthn.get"], challenge: bytes, origin: str) -> None:
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError) as e:  # ValueError: bad UTF-8, bad JSON, integer over 4300 digits
        raise WebAuthnError("clientDataJSON is not JSON") from e
    if not isinstance(data, dict):
        raise WebAuthnError("clientDataJSON is not an object")
    if data.get("type") != kind:
        raise WebAuthnError("wrong ceremony type")
    got = data.get("challenge")
    if not isinstance(got, str) or not hmac.compare_digest(got.encode(), b64url_encode(challenge).encode()):
        raise WebAuthnError("challenge does not match")
    if data.get("origin") != origin:
        raise WebAuthnError("origin does not match")
    if data.get("crossOrigin") is True:
        raise WebAuthnError("cross-origin ceremonies are refused")


def _check_flags_and_rp(auth: AuthData, rp_id: str) -> None:
    if not hmac.compare_digest(auth.rp_id_hash, hashlib.sha256(rp_id.encode()).digest()):
        raise WebAuthnError("rpId hash does not match")
    if not auth.flags & FLAG_UP:
        raise WebAuthnError("user presence missing")
    if not auth.flags & FLAG_UV:
        raise WebAuthnError("user verification missing")


@dataclass(frozen=True, slots=True)
class NewCredential:
    credential_id: bytes
    alg: int
    cose_key: bytes
    sign_count: int


def verify_registration(
    client_data_json: bytes, attestation_object: bytes, challenge: bytes, origin: str, rp_id: str
) -> NewCredential:
    _client_data(client_data_json, "webauthn.create", challenge, origin)
    att = cbor_decode(attestation_object)
    if not isinstance(att, dict) or not isinstance(att.get("authData"), bytes):
        raise WebAuthnError("attestationObject is malformed")
    if att.get("fmt") != "none" or att.get("attStmt") != {}:
        raise WebAuthnError("only attestation format none is accepted")
    auth = parse_auth_data(att["authData"])
    _check_flags_and_rp(auth, rp_id)
    if auth.credential is None:
        raise WebAuthnError("no credential in the attestation")
    alg, _ = parse_cose_key(auth.credential.cose_key)
    return NewCredential(auth.credential.credential_id, alg, auth.credential.cose_key, auth.sign_count)


@dataclass(frozen=True, slots=True)
class StoredKey:
    alg: int
    cose_key: bytes
    sign_count: int


def verify_assertion(
    client_data_json: bytes,
    authenticator_data: bytes,
    signature: bytes,
    challenge: bytes,
    origin: str,
    rp_id: str,
    stored: StoredKey,
) -> int:
    """Returns the new sign count to store."""
    _client_data(client_data_json, "webauthn.get", challenge, origin)
    auth = parse_auth_data(authenticator_data)
    _check_flags_and_rp(auth, rp_id)
    alg, key = parse_cose_key(stored.cose_key)
    if alg != stored.alg:
        raise WebAuthnError("stored key does not match its algorithm")
    if not verify_signature(key, authenticator_data + hashlib.sha256(client_data_json).digest(), signature):
        raise WebAuthnError("signature is not valid")
    if auth.sign_count <= stored.sign_count and stored.sign_count != 0:
        # A counter that does not increase is a clone signal, back to 0 included; only 0 then 0 (a synced
        # passkey that never counts) is fine.
        raise WebAuthnError("sign count did not increase: the passkey may be cloned")
    return auth.sign_count
