"""The contract side of the API: the template catalogue, the guided create, the sign evidence and the deal's
contract block. Every fact comes from the registry in domain/templates.py or from the stored Contract."""

from __future__ import annotations

import unicodedata
from datetime import UTC, datetime, timedelta, timezone
from typing import Any, cast

from trato.domain.contract_fields import INVISIBLE, Bounds, FieldSpec
from trato.domain.contract_model import Category
from trato.domain.model import Deal, SignEvidence
from trato.domain.money import Mxn
from trato.domain.templates import (
    CATEGORIES,
    LEGACY_CLAUSES,
    LEGACY_NOTE,
    MAX_TITLE,
    TEMPLATES,
    Drafted,
    FieldErrors,
    draft,
    newest,
)
from trato.handlers import wiring
from trato.handlers.accounts_routes import header, resp, session_account

MEXICO_CITY = timezone(timedelta(hours=-6))
MAX_USER_AGENT = 300
_NAME_MARKS = frozenset(" '.-")


def _day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone(MEXICO_CITY).date().isoformat()


def stamp(ms: int) -> str:
    """A moment as the parties read it: Mexico City time."""
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone(MEXICO_CITY).strftime("%Y-%m-%d %H:%M")


def bounds() -> Bounds:
    deps = wiring.get()
    now = deps.now_ms()
    # The refund deadline is a clock time on its day; the day before ends ahead of it, whenever the deal is paid.
    return Bounds(_day(now), _day(now + deps.policy.meetup_ttl_ms - 24 * 3600 * 1000))


def _field(spec: FieldSpec) -> dict[str, Any]:
    return {
        "key": spec.key,
        "label": spec.label,
        "kind": spec.kind,
        "required": spec.required,
        "maxLength": spec.max_len or None,
        "min": spec.low if spec.kind == "INT" else None,
        "max": spec.high if spec.kind == "INT" else None,
        "default": spec.default,
        "options": [{"value": value, "label": label} for value, label in spec.options],
        "help": spec.help,
    }


def templates_view() -> dict[str, Any]:
    b = bounds()
    newest_ones = [newest(c) for c in CATEGORIES]
    return {
        "today": b.today,
        "meetBy": b.meet_by,
        "templates": [
            {
                "category": t.category,
                "version": t.version,
                "label": t.label,
                "askTitle": t.title is None,
                "fields": [_field(f) for f in t.fields],
            }
            for t in newest_ones
        ],
    }


def parse_new(body: dict[str, Any], amount: Mxn) -> Drafted | dict[str, Any]:
    """The drafted contract for a create body, or the 400 response that names what is wrong."""
    category = body.get("category", "GENERAL")
    if not isinstance(category, str) or category not in CATEGORIES:
        return resp(400, {"error": "CATEGORY_INVALID", "detail": f"category: one of {', '.join(CATEGORIES)}"})
    raw = body.get("fields", {})
    if not isinstance(raw, dict):
        return resp(400, {"error": "FIELDS_INVALID", "detail": "fields: an object", "fields": {}})
    made = draft(cast(Category, category), cast("dict[str, object]", raw), body.get("title"), amount, bounds())
    if isinstance(made, Drafted):
        return made
    return _refusal(made)


def _refusal(errors: FieldErrors) -> dict[str, Any]:
    if errors.fields:
        out: dict[str, Any] = {"error": "FIELDS_INVALID", "detail": "fields: fix the ones listed"}
        out["fields"] = dict(errors.fields)
        if errors.title is not None:
            out["title"] = errors.title
        return resp(400, out)
    return resp(400, {"error": "TITLE_INVALID", "detail": f"title: a text of 1 to {MAX_TITLE} characters"})


def _is_name(name: object) -> bool:
    return (
        isinstance(name, str)
        and 2 <= len(name) <= 80
        and INVISIBLE.search(name) is None
        and all(c.isalpha() or c in _NAME_MARKS for c in name)
        and sum(c.isalpha() for c in name) >= 2
    )


def sign_evidence(
    body: dict[str, Any], headers: dict[str, str], ip: str, via_token: bool
) -> SignEvidence | dict[str, Any]:
    """What the sign body and the request say about who agreed. It records what arrives: `agreed` is true only
    for a JSON true, and the name is optional but must look like a name when present."""
    name = body.get("name")
    if isinstance(name, str):
        name = unicodedata.normalize("NFC", " ".join(name.split())) or None
    if name is not None and not _is_name(name):
        return resp(400, {"error": "NAME_INVALID", "detail": "name: 2 to 80 letters, spaces, apostrophes, . and -"})
    account = None if via_token else session_account(headers)
    return SignEvidence(body.get("agreed") is True, name, ip, header(headers, "user-agent")[:MAX_USER_AGENT], account)


def contract_view(deal: Deal) -> dict[str, Any]:
    """The text both parties read, straight from what the terms hash sealed."""
    c = deal.terms.contract
    if c is None:
        return {
            "category": None,
            "version": None,
            "label": "Condiciones de la app",
            "summary": None,
            "clauses": list(LEGACY_CLAUSES),
            "sealed": False,
            "note": LEGACY_NOTE,
        }
    label = TEMPLATES[(c.category, c.version)].label if (c.category, c.version) in TEMPLATES else c.category
    return {
        "category": c.category,
        "version": c.version,
        "label": label,
        "summary": c.summary,
        "clauses": list(c.clauses),
        "sealed": True,
        "note": None,
    }
