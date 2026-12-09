"""F-38: per-sale contracts. Kinds, rendering, pinned texts, and (later units) the hash and the signature."""

import hashlib
import json
from typing import Any

import pytest

from trato.domain.contract_fields import Bounds, FieldSpec, Kind, long_date, parse_field, valid_date
from trato.domain.money import Mxn, format_mxn
from trato.domain.templates import CATEGORIES, TEMPLATES, Drafted, FieldErrors, Template, draft, newest

B = Bounds("2026-12-08", "2026-12-11")
AMOUNT = Mxn(900000)
IMEI = "490154203237518"

ELECTRONICS_ALL: dict[str, Any] = {
    "brand": "Apple",
    "model": "iPhone 13",
    "imei_or_serial": IMEI,
    "battery": 88,
    "accessories": "cargador",
    "condition": "GOOD",
    "notes": "un rayón en la tapa",
    "meet_place": "Plaza Fiesta",
    "meet_date": "2026-12-10",
    "meet_time": "18:00",
    "inspect_minutes": 20,
}
SAMPLES: dict[str, tuple[dict[str, Any], dict[str, Any], str | None]] = {
    "ELECTRONICS": (
        {"brand": "Apple", "model": "iPhone 13", "imei_or_serial": IMEI, "condition": "NEW"},
        ELECTRONICS_ALL,
        None,
    ),
    "TICKETS": (
        {"event": "Zoé en el Auditorio", "event_date": "2026-12-20", "transfer": "APP"},
        {
            "event": "Zoé en el Auditorio",
            "event_date": "2026-12-20",
            "transfer": "PRINTED",
            "event_time": "20:30",
            "seat": "Zona B",
            "condition": "LIKE_NEW",
            "notes": "sin tachaduras",
            "meet_place": "Metro Hidalgo",
            "meet_date": "2026-12-09",
            "meet_time": "09:15",
            "inspect_minutes": 5,
        },
        None,
    ),
    "BICYCLES": (
        {"serial": "wtu-123 456", "condition": "FOR_PARTS"},
        {"serial": "WTU123456", "size": "M", "condition": "WITH_DETAILS", "notes": "llanta trasera nueva"},
        "Bici rodada 29",
    ),
    "GENERAL": ({}, {"condition": "GOOD", "notes": "con caja", "meet_place": "Tec", "inspect_minutes": 60}, "Lámpara"),
}


def field(kind: Kind, **kw: Any) -> FieldSpec:
    return FieldSpec("k", "K", kind, **kw)


@pytest.mark.parametrize(
    ("spec", "raw", "expect"),
    [
        (field("TEXT", max_len=10), "  hola   mundo ", ("hola mundo", None)),
        (field("TEXT", max_len=10), "x" * 11, (None, "TOO_LONG")),
        (field("TEXT", max_len=10), 5, (None, "NOT_TEXT")),
        (field("TEXT", max_len=10), "a\u202eb", (None, "NOT_TEXT")),
        (field("TEXT", max_len=40), "mira http://x.mx", (None, "HAS_LINK")),
        (field("TEXT", max_len=40), "WWW.sitio.mx", (None, "HAS_LINK")),
        (field("TEXT", max_len=40), "a://b", (None, "HAS_LINK")),
        (field("TEXT", required=True, max_len=10), "   ", (None, "REQUIRED")),
        (field("TEXT", required=True, max_len=10), None, (None, "REQUIRED")),
        (field("TEXT", max_len=10), "", (None, None)),
        (field("CHOICE", options=(("A", "a"),)), "A", ("A", None)),
        (field("CHOICE", options=(("A", "a"),)), "B", (None, "NOT_AN_OPTION")),
        (field("CHOICE", options=(("A", "a"),)), 1, (None, "NOT_AN_OPTION")),
        (field("INT", low=5, high=60, default=15), None, (15, None)),
        (field("INT", low=5, high=60, default=15), 5, (5, None)),
        (field("INT", low=5, high=60, default=15), 61, (None, "OUT_OF_RANGE")),
        (field("INT", low=5, high=60), True, (None, "NOT_A_NUMBER")),
        (field("INT", low=5, high=60), 5.5, (None, "NOT_A_NUMBER")),
        (field("INT", low=5, high=60), "7", (None, "NOT_A_NUMBER")),
        (field("DATE"), "2026-12-08", ("2026-12-08", None)),
        (field("DATE"), "2026-12-07", (None, "OUT_OF_RANGE")),
        (field("DATE"), "2027-02-29", (None, "BAD_DATE")),
        (field("DATE"), "2028-02-29", ("2028-02-29", None)),
        (field("DATE"), "2026-1-1", (None, "BAD_DATE")),
        (field("DATE"), 20261208, (None, "BAD_DATE")),
        (FieldSpec("meet_date", "d", "DATE"), "2026-12-12", (None, "OUT_OF_RANGE")),
        (FieldSpec("meet_date", "d", "DATE"), "2026-12-11", ("2026-12-11", None)),
        (field("TIME"), "00:00", ("00:00", None)),
        (field("TIME"), "23:59", ("23:59", None)),
        (field("TIME"), "24:00", (None, "BAD_TIME")),
        (field("TIME"), "9:30", (None, "BAD_TIME")),
        (field("IMEI_OR_SERIAL"), IMEI, (IMEI, None)),
        (field("IMEI_OR_SERIAL"), "49015 4203-237518", (IMEI, None)),
        (field("IMEI_OR_SERIAL"), "490154203237517", (None, "IMEI_CHECK")),
        (field("IMEI_OR_SERIAL"), "ab-12 cd", ("AB12CD", None)),
        (field("IMEI_OR_SERIAL"), "ab", (None, "BAD_SERIAL")),
        (field("IMEI_OR_SERIAL"), "ab!12", (None, "BAD_SERIAL")),
        (field("IMEI_OR_SERIAL"), 12345, (None, "BAD_SERIAL")),
        (field("SERIAL"), IMEI + "0", (IMEI + "0", None)),
        (field("SERIAL"), "490154203237517", ("490154203237517", None)),
        (field("SERIAL"), "x" * 31, (None, "BAD_SERIAL")),
    ],
)
def test_each_kind_accepts_its_values_and_refuses_the_rest(spec: FieldSpec, raw: object, expect: Any) -> None:
    assert parse_field(spec, raw, B) == expect


def test_dates_and_money_read_like_people_write_them() -> None:
    assert long_date("2026-12-10") == "10 de diciembre de 2026" and long_date("2027-03-01") == "1 de marzo de 2027"
    assert valid_date("2024-02-29") and not valid_date("2100-02-29") and not valid_date("2026-13-01")
    assert format_mxn(AMOUNT) == "$9,000.00" and format_mxn(Mxn(1)) == "$0.01"


def drafted(category: Any, raw: dict[str, Any], title: Any = None) -> Drafted:
    result = draft(category, raw, title, AMOUNT, B)
    assert isinstance(result, Drafted), result
    return result


@pytest.mark.parametrize("category", CATEGORIES)
def test_every_version_renders_with_only_required_and_with_all_fields(category: Any) -> None:
    required, everything, typed = SAMPLES[category]
    for raw in (required, everything):
        made = drafted(category, raw, typed)
        text = "\n".join((made.contract.summary, *made.contract.clauses))
        assert made.title in made.contract.summary
        for key, value in made.contract.fields:
            if key in ("condition", "transfer"):
                continue
            shown = long_date(str(value)) if key in ("event_date", "meet_date") else str(value)
            assert shown in text, (key, shown)
    assert drafted(category, required, typed).contract.fields[-1] == ("inspect_minutes", 15)


def test_the_text_of_electronics_is_the_design_text() -> None:
    made = drafted("ELECTRONICS", ELECTRONICS_ALL)
    assert made.title == "Apple iPhone 13"
    assert made.contract.summary == (
        "Apple iPhone 13 por $9,000.00, estado «Buen estado». Quien compra lo revisa hasta 20 minutos "
        "en el encuentro antes de mostrar su QR."
    )
    assert made.contract.clauses[0] == f"Quien vende entrega Apple iPhone 13, con IMEI {IMEI}."
    assert made.contract.clauses[-4] == "Encuentro: Plaza Fiesta, 10 de diciembre de 2026, 18:00."
    assert (
        made.contract.clauses[-1]
        == "Si no se ven antes del plazo que marca la app, el dinero regresa completo a quien compra."
    )


def test_serial_and_state_wording_follow_the_value_and_the_category() -> None:
    assert (
        "con número de serie AB12CD."
        in drafted("ELECTRONICS", {**SAMPLES["ELECTRONICS"][0], "imei_or_serial": "ab-12cd"}).contract.clauses[0]
    )
    assert (
        "Quien vende no indicó el estado; quien compra lo revisa en el encuentro."
        in drafted("GENERAL", {}, "Silla").contract.clauses
    )
    tickets = drafted("TICKETS", SAMPLES["TICKETS"][0]).contract.clauses
    assert not any(c.startswith("Estado") or "no indicó" in c for c in tickets)
    assert drafted("TICKETS", SAMPLES["TICKETS"][0]).title == "Boleto: Zoé en el Auditorio"
    assert (
        "transfiere el boleto a la cuenta" in tickets[1]
        and "impreso" in drafted("TICKETS", SAMPLES["TICKETS"][1]).contract.clauses[1]
    )


def test_draft_reports_every_bad_field_at_once() -> None:
    bad = {
        "brand": "",
        "model": "x" * 50,
        "imei_or_serial": "490154203237517",
        "battery": 101,
        "zzz": 1,
        "meet_date": "2020-01-01",
    }
    result = draft("ELECTRONICS", bad, None, AMOUNT, B)
    assert isinstance(result, FieldErrors) and result.title is None
    assert dict(result.fields) == {
        "zzz": "UNKNOWN_FIELD",
        "brand": "REQUIRED",
        "model": "TOO_LONG",
        "imei_or_serial": "IMEI_CHECK",
        "battery": "OUT_OF_RANGE",
        "condition": "REQUIRED",
        "meet_date": "OUT_OF_RANGE",
    }


def test_a_typed_title_is_refused_where_the_template_builds_it_and_required_where_it_does_not() -> None:
    for category in ("ELECTRONICS", "TICKETS"):
        result = draft(category, SAMPLES[category][0], "Mi título", AMOUNT, B)
        assert isinstance(result, FieldErrors) and result.title == "TITLE_INVALID"
    for title in (None, "", "  ", 7, "x" * 81, "mira www.x.mx"):
        result = draft("GENERAL", {}, title, AMOUNT, B)
        assert isinstance(result, FieldErrors) and result.title == "TITLE_INVALID"
    assert drafted("GENERAL", {}, "  Mesa   de   centro ").title == "Mesa de centro"


def test_a_derived_title_always_fits_the_title_limit() -> None:
    longest = {"brand": "b" * 30, "model": "m" * 49, "imei_or_serial": IMEI, "condition": "NEW"}
    assert len(drafted("ELECTRONICS", longest).title) == 80
    assert len(drafted("TICKETS", {"event": "e" * 72, "event_date": "2026-12-20", "transfer": "APP"}).title) == 80


def sha(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def spec_of(t: Template) -> list[Any]:
    return [
        [f.key, f.label, f.kind, f.required, f.max_len, f.low, f.high, f.default, f.options, f.help] for f in t.fields
    ]


PINNED = {
    ("ELECTRONICS", 1): (
        "8eb401c988f26d73fe218b1c737354f97b2c57a7680b57979f60d6813d6b4268",
        "fbaa5ebbdd03502a5b242805511b923f679fe8b6844a0345ad75b58980ddf7d9",
    ),
    ("TICKETS", 1): (
        "5f3551fd2e3052befc5852ca7adfb152970f0288817b39bd4fcab05778ec816a",
        "cd777c25af4b7ee498b0591c38e3638dee4daa2a94f23fc9e0083cd0397a2e30",
    ),
    ("BICYCLES", 1): (
        "cd6e73c90262d3916dafb40524ad3e6b78416e5e64a6fa75466448a15022f637",
        "0dd67d2539c4860117d35d8426455aa83135e0d72460c9972cb7215e799352a4",
    ),
    ("GENERAL", 1): (
        "d0fa7912ff9b8970cd7382f75eed6bc36493aa965c1c467540b078f6f33c7dbd",
        "450811a0ad17039d0d6e975a6858a599e4b9e47b04bad1debb66efba9058dfd3",
    ),
}


def test_a_released_version_never_changes() -> None:
    got: dict[Any, tuple[str, str]] = {}
    for (category, version), template in TEMPLATES.items():
        _, everything, typed = SAMPLES[category]
        sample = drafted(category, everything, typed).contract
        got[(category, version)] = (sha(spec_of(template)), sha([sample.summary, *sample.clauses]))
    assert got == PINNED


def test_the_newest_version_is_the_one_a_new_deal_uses() -> None:
    for category in CATEGORIES:
        assert newest(category).version == max(v for c, v in TEMPLATES if c == category)
        assert (
            drafted(category, SAMPLES[category][0], SAMPLES[category][2]).contract.version == newest(category).version
        )
