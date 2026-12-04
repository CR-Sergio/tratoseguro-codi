"""Password hashing and the rules a password must pass (no AWS)."""

import pytest

from trato.adapters.passwords import (
    DUMMY_HASH,
    code_hash,
    hash_password,
    mask_email,
    new_code,
    normalize_email,
    password_problem,
    verify_password,
)


def test_hash_has_the_documented_format() -> None:
    scheme, n, r, p, salt, key = hash_password("una contraseña larga").split("$")
    assert (scheme, n, r, p) == ("scrypt", str(2**14), "8", "1")
    assert len(salt) == 22 and len(key) == 43  # 16 and 32 bytes, base64url without padding


def test_each_hash_gets_its_own_salt_and_never_holds_the_password() -> None:
    a, b = hash_password("una contraseña larga"), hash_password("una contraseña larga")
    assert a != b and "contraseña" not in a


def test_verify_accepts_the_right_password_only() -> None:
    stored = hash_password("una contraseña larga")
    assert verify_password("una contraseña larga", stored)
    assert not verify_password("una contraseña larga!", stored)
    assert not verify_password("", stored)


@pytest.mark.parametrize("junk", ["", "plain", "md5$1$2$3$4$5", "scrypt$x$8$1$AA$AA", "scrypt$16384$8$1$!!$!!"])
def test_verify_refuses_a_stored_value_that_is_not_ours(junk: str) -> None:
    assert not verify_password("una contraseña larga", junk)


def test_the_dummy_hash_never_matches_a_real_password() -> None:
    assert DUMMY_HASH.startswith("scrypt$") and not verify_password("una contraseña larga", DUMMY_HASH)


@pytest.mark.parametrize(
    "password,email",
    [
        ("corta", "a@b.mx"),
        ("a" * 9, "a@b.mx"),
        ("a" * 129, "a@b.mx"),
        ("Ana@Correo.com", "ana@correo.com"),
        ("password123", "a@b.mx"),
        ("QWERTYUIOP", "a@b.mx"),
        ("xxxxxxxxxxxx", "a@b.mx"),
        (None, "a@b.mx"),
        (1234567890123, "a@b.mx"),
    ],
)
def test_every_rejected_password_rule(password: object, email: str) -> None:
    assert password_problem(password, email)


@pytest.mark.parametrize("password", ["a1b2c3d4e5", "una contraseña larga", "ñandú-café-12" * 9 + "x", "a" * 127 + "b"])
def test_accepted_passwords(password: str) -> None:
    assert len(password) <= 128 and password_problem(password, "ana@correo.com") is None


def test_email_is_trimmed_and_lowercased_and_plus_tags_stay() -> None:
    assert normalize_email("  Ana+Trato@Correo.COM ") == "ana+trato@correo.com"
    for bad in ("", "ana", "ana@", "@x.mx", "a b@x.mx", "ana@x", "a@@x.mx", 5, None, "a@" + "x" * 300 + ".mx"):
        assert normalize_email(bad) is None


def test_codes_are_six_digits_and_stored_as_a_salted_hash() -> None:
    codes = {new_code() for _ in range(50)}
    assert all(len(c) == 6 and c.isdigit() for c in codes)
    assert code_hash("a@b.mx", "123456") != code_hash("c@d.mx", "123456")
    assert "123456" not in code_hash("a@b.mx", "123456")


def test_masked_email() -> None:
    assert mask_email("mario@gmail.com") == "ma***@gmail.com"


def test_128_characters_is_the_longest_password() -> None:
    assert password_problem("x1" * 64, "a@b.mx") is None
    assert password_problem("x1" * 64 + "z", "a@b.mx") == "La contraseña puede tener máximo 128 caracteres."
