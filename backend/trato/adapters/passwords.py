"""Passwords and one-time codes, standard library only (design: docs/design/email-accounts-and-hiding.md).

A password is stored as `scrypt$n$r$p$salt$hash` (base64url). A code is six digits, stored only as SHA-256."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import unicodedata

SCRYPT_N, SCRYPT_R, SCRYPT_P, SALT_BYTES, KEY_BYTES = 2**14, 8, 1, 16, 32
MIN_LEN, MAX_LEN = 10, 128
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s.]+(\.[^@\s.]+)+$")

_COMMON = frozenset(
    [
        "password1234",
        "1234567890",
        "12345678910",
        "qwertyuiop",
        "asdfghjkl1",
        "iloveyou123",
        "contrasena1",
        "contrasena123",
        "password123",
        "passw0rd123",
        "abcdefghij",
        "1q2w3e4r5t",
        "0123456789",
        "0987654321",
        "qwerty12345",
        "mexico12345",
        "trato12345",
        "tratoseguro",
        "1234512345",
        "aaaaaaaaaa",
        "1111111111",
        "0000000000",
        "password12",
        "welcome1234",
        "letmein1234",
        "administrador",
        "contrasena12",
        "bienvenido1",
        "123456789a",
        "a123456789",
    ]
)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=KEY_BYTES, maxmem=64 * 1024 * 1024)


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = secrets.token_bytes(SALT_BYTES) if salt is None else salt
    key = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(key)}"


def verify_password(password: str, stored: str) -> bool:
    """False for a wrong password and for a stored value that is not our format. Constant-time compare."""
    try:
        scheme, n, r, p, salt, key = stored.split("$")
        if scheme != "scrypt":
            return False
        actual = _scrypt(password, _unb64(salt), int(n), int(r), int(p))
        return hmac.compare_digest(actual, _unb64(key))
    except ValueError:
        return False


# An unknown email still pays for one scrypt, so a wrong email and a wrong password take the same time.
DUMMY_HASH = hash_password("not-a-real-password", bytes(SALT_BYTES))


def _folded(password: str) -> str:
    """Lowercase without accents, so `Contraseña123` meets the list's `contrasena123`."""
    return "".join(c for c in unicodedata.normalize("NFKD", password.lower()) if not unicodedata.combining(c))


def password_problem(password: object, email: str) -> str | None:
    """Why this password is refused, in words for the person, or None."""
    if not isinstance(password, str):
        return "Escribe una contraseña."
    if len(password) < MIN_LEN:
        return f"La contraseña debe tener al menos {MIN_LEN} caracteres."
    if len(password) > MAX_LEN:
        return f"La contraseña puede tener máximo {MAX_LEN} caracteres."
    if password.strip().lower() == email.strip().lower():
        return "La contraseña no puede ser tu correo."
    if _folded(password) in _COMMON or len(set(password)) == 1:
        return "Esa contraseña es muy común. Elige otra."
    return None


def normalize_email(raw: object) -> str | None:
    """Trimmed and lowercased; `+` tags are kept. None if it does not look like an address."""
    if not isinstance(raw, str):
        return None
    email = raw.strip().lower()
    return email if len(email) <= 254 and EMAIL_RE.match(email) else None


def new_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def code_hash(email: str, code: str) -> str:
    return hashlib.sha256(f"{email}\n{code}".encode()).hexdigest()


def mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2]}***@{domain}"
