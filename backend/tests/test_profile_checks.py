"""The pure checks of the profile: CLABE, legal name, phone. Every number here is synthetic."""

import pytest

from trato.adapters.profile import (
    check_digit,
    clabe_problem,
    mask_clabe,
    normalize_legal_name,
    normalize_phone,
)

VALID = ["012000123456789015", "002000000000000011", "638000987654321015", "072000555555555512"]


@pytest.mark.parametrize("clabe", VALID)
def test_a_valid_clabe_passes(clabe: str) -> None:
    assert clabe_problem(clabe) is None


def test_the_check_digit_uses_weights_3_7_1() -> None:
    assert [check_digit(c[:17]) for c in VALID] == [int(c[17]) for c in VALID]


@pytest.mark.parametrize("digit", [d for d in "0123456789" if d != "5"])
def test_a_wrong_check_digit_fails(digit: str) -> None:
    assert clabe_problem("01200012345678901" + digit) is not None


@pytest.mark.parametrize(
    "bad",
    [
        "999000123456789010",  # no such bank
        "01200012345678901",  # 17 digits
        "0120001234567890155",  # 19 digits
        "01200012345678901a",  # a letter
        "012 000123456789015",  # a space
        "012000123456789015 ",  # a trailing space
        "０１２０００１２３４５６７８９０１５",  # full-width digits
        "",
        None,
        12000123456789015,
    ],
)
def test_other_mistakes_fail(bad: object) -> None:
    assert isinstance(clabe_problem(bad), str)


def test_an_unknown_bank_is_named_as_the_problem_even_with_a_right_check_digit() -> None:
    first17 = "99900012345678901"
    clabe = first17 + str(check_digit(first17))
    assert "banco" in (clabe_problem(clabe) or "")


def test_the_mask_shows_only_the_bank_and_the_last_4() -> None:
    assert mask_clabe("012000123456789015") == {"bank": "BBVA México", "last4": "9015"}


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Ana María Pérez", "Ana María Pérez"),
        ("  José   Luis  ", "José Luis"),
        ("Ana\tGarcía\n", "Ana García"),
        ("Jean-Paul O'Brien", "Jean-Paul O'Brien"),
        ("Nuñez D’Angelo", "Nuñez D’Angelo"),
        ("Li", "Li"),
    ],
)
def test_legal_names_that_pass_are_normalized(raw: str, clean: str) -> None:
    assert normalize_legal_name(raw) == clean


@pytest.mark.parametrize(
    "bad", ["A", " ", "", "Ana2", "Ana_B", "Ana <b>", "-Ana", "Ana-", "Ana--Paz", "x" * 121, None, 7, "Ana\u0000"]
)
def test_legal_names_that_fail(bad: object) -> None:
    assert normalize_legal_name(bad) is None


def test_the_longest_name_passes() -> None:
    assert normalize_legal_name("x" * 120) == "x" * 120


@pytest.mark.parametrize(
    ("raw", "digits"),
    [
        ("8112345678", "8112345678"),
        ("81 1234 5678", "8112345678"),
        ("+52 (81) 1234-5678", "8112345678"),
        ("528112345678", "8112345678"),
    ],
)
def test_phones_are_ten_digits(raw: str, digits: str) -> None:
    assert normalize_phone(raw) == digits


@pytest.mark.parametrize("bad", ["", "123456789", "81123456789", "81123456a8", "+1 8112345678", None, 8112345678])
def test_bad_phones_fail(bad: object) -> None:
    assert normalize_phone(bad) is None


def test_the_contact_email_check() -> None:
    from trato.config import parse_contact_email

    assert parse_contact_email(None) is None and parse_contact_email("  ") is None
    assert parse_contact_email(" datos@example.com ") == "datos@example.com"
    for bad in ("datos", "datos@", "@example.com", "a b@example.com", "datos@example"):
        with pytest.raises(ValueError, match="contactEmail"):
            parse_contact_email(bad)
