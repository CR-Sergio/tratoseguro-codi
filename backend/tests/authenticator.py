"""A software passkey for tests: real ES256 / RS256 keys from `cryptography`, real authenticatorData,
a tiny CBOR writer. It signs exactly what a phone would, with knobs to break one thing at a time."""

from __future__ import annotations

import hashlib
import json
import os
import struct
from typing import Any

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa

from trato.adapters.webauthn import b64url_encode

UP, UV, AT = 0x01, 0x04, 0x40


def cbor(v: Any) -> bytes:
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        if n < 256:
            return bytes([major << 5 | 24, n])
        return bytes([major << 5 | 25]) + struct.pack(">H", n)

    if isinstance(v, bool) or v is None:
        raise TypeError("not in the subset")
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        return head(3, len(v.encode())) + v.encode()
    if isinstance(v, list):
        return head(4, len(v)) + b"".join(cbor(i) for i in v)
    return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())


class Authenticator:
    def __init__(self, alg: int = -7) -> None:
        self.alg, self.credential_id, self.sign_count = alg, os.urandom(32), 0
        if alg == -7:
            self.key: Any = ec.generate_private_key(ec.SECP256R1())
            nums = self.key.public_key().public_numbers()
            self.cose = cbor({1: 2, 3: -7, -1: 1, -2: nums.x.to_bytes(32, "big"), -3: nums.y.to_bytes(32, "big")})
        else:
            self.key = rsa.generate_private_key(65537, 2048)
            nums = self.key.public_key().public_numbers()
            self.cose = cbor({1: 3, 3: -257, -1: nums.n.to_bytes(256, "big"), -2: nums.e.to_bytes(3, "big")})

    @property
    def id(self) -> str:
        return b64url_encode(self.credential_id)

    def _client(self, kind: str, challenge: str, origin: str, extra: dict[str, Any] | None = None) -> bytes:
        data = {"type": kind, "challenge": challenge, "origin": origin, "crossOrigin": False}
        return json.dumps({**data, **(extra or {})}).encode()

    def _sign(self, message: bytes) -> bytes:
        if self.alg == -7:
            return self.key.sign(message, ec.ECDSA(hashes.SHA256()))
        return self.key.sign(message, padding.PKCS1v15(), hashes.SHA256())

    def create(
        self, challenge: str, origin: str, rp_id: str, *, flags: int = UP | UV | AT, fmt: str = "none",
        rp_hash_of: str | None = None, challenge_in_client: str | None = None, origin_in_client: str | None = None,
        client_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        rp_hash = hashlib.sha256((rp_hash_of or rp_id).encode()).digest()
        auth = rp_hash + bytes([flags]) + struct.pack(">I", self.sign_count)
        auth += b"\x00" * 16 + struct.pack(">H", len(self.credential_id)) + self.credential_id + self.cose
        att = cbor({"fmt": fmt, "attStmt": {} if fmt == "none" else {"sig": b"x"}, "authData": auth})
        client = self._client(
            "webauthn.create", challenge_in_client or challenge, origin_in_client or origin, client_extra
        )
        return {
            "id": self.id,
            "rawId": self.id,
            "type": "public-key",
            "response": {"clientDataJSON": b64url_encode(client), "attestationObject": b64url_encode(att)},
        }

    def get(
        self, challenge: str, origin: str, rp_id: str, *, flags: int = UP | UV, count: int | None = None,
        rp_hash_of: str | None = None, challenge_in_client: str | None = None, origin_in_client: str | None = None,
        user_handle: bytes | None = None, tamper: bool = False, client_extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:  # fmt: skip
        self.sign_count = self.sign_count + 1 if count is None else count
        rp_hash = hashlib.sha256((rp_hash_of or rp_id).encode()).digest()
        auth = rp_hash + bytes([flags]) + struct.pack(">I", self.sign_count)
        client = self._client(
            "webauthn.get", challenge_in_client or challenge, origin_in_client or origin, client_extra
        )
        sig = self._sign(auth + hashlib.sha256(client).digest())
        if tamper:
            sig = sig[:-1] + bytes([sig[-1] ^ 1])
        response: dict[str, Any] = {
            "clientDataJSON": b64url_encode(client),
            "authenticatorData": b64url_encode(auth),
            "signature": b64url_encode(sig),
        }
        if user_handle is not None:
            response["userHandle"] = b64url_encode(user_handle)
        return {"id": self.id, "rawId": self.id, "type": "public-key", "response": response}
