"""The contract templates and the one entry point that builds a Contract. Source: docs/design/contracts.md.

TEMPLATES only grows: a released (category, version) never changes, and a new deal uses the newest version.
The parser, the renderer, the form and GET /deals/templates all read this registry."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import get_args

from trato.domain.contract_fields import Bounds, FieldSpec, Value, clean_text, long_date, parse_field
from trato.domain.contract_model import Category, Contract
from trato.domain.money import Mxn, format_mxn

MAX_TITLE = 80
Values = Mapping[str, Value]
CATEGORIES: tuple[Category, ...] = get_args(Category)

LEGACY_CLAUSES = (
    "La entrega es en persona. Quien compra revisa el artículo ahí mismo.",
    "Quien compra paga con CoDi y el dinero queda guardado. Nadie lo puede mover.",
    "Si todo cuadra, quien vende escanea el QR de quien compra y recibe su dinero.",
    "Si no se ven antes del plazo, el dinero regresa completo a quien compra.",
)
LEGACY_NOTE = (
    "Estas son las condiciones que la app mostraba al firmar. No forman parte de la huella: "
    "la huella sella el título, el monto, la entrega y las fotos."
)

CONDITIONS = (
    ("NEW", "Nuevo", "sin usar y en su empaque"),
    ("LIKE_NEW", "Como nuevo", "usado, sin marcas visibles y funciona completo"),
    ("GOOD", "Buen estado", "con marcas leves de uso y funciona completo"),
    ("WITH_DETAILS", "Con detalles", "con marcas visibles o fallas que quien vende describe en los detalles"),
    ("FOR_PARTS", "Para piezas", "no funciona completo y se vende como está"),
)


@dataclass(frozen=True, slots=True)
class Rendered:
    summary: str
    clauses: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Template:
    category: Category
    version: int
    label: str
    fields: tuple[FieldSpec, ...]
    title: Callable[[Values], str] | None  # None: the seller types the title
    render: Callable[[Values, str, Mxn], Rendered]


@dataclass(frozen=True, slots=True)
class Drafted:
    title: str
    contract: Contract


@dataclass(frozen=True, slots=True)
class FieldErrors:
    title: str | None  # an error code for the title, when there is one
    fields: tuple[tuple[str, str], ...]  # (key, error code) for every bad field


def _common_fields(condition_required: bool) -> tuple[FieldSpec, ...]:
    return (
        FieldSpec(
            "condition",
            "Estado",
            "CHOICE",
            condition_required,
            options=tuple((v, label) for v, label, _ in CONDITIONS),
        ),
        FieldSpec("notes", "Detalles", "TEXT", max_len=200, help="Fallas, marcas o lo que quien compra debe saber."),
        FieldSpec("meet_place", "Lugar del encuentro", "TEXT", max_len=100),
        FieldSpec("meet_date", "Día del encuentro", "DATE"),
        FieldSpec("meet_time", "Hora del encuentro", "TIME"),
        FieldSpec("inspect_minutes", "Minutos para revisar", "INT", low=5, high=60, default=15),
    )


def _condition(v: Values) -> tuple[str, str] | None:
    return next(((label, meaning) for key, label, meaning in CONDITIONS if key == v.get("condition")), None)


def _common(v: Values, category: Category, amount: Mxn) -> tuple[str, ...]:
    out: list[str] = []
    condition, notes = _condition(v), v.get("notes")
    if condition is not None:
        line = f"Estado: {condition[0]}, es decir, {condition[1]}."
        out.append(line + (f" Detalles que declara quien vende: {notes}." if notes else ""))
    elif category == "GENERAL":
        line = "Quien vende no indicó el estado; quien compra lo revisa en el encuentro."
        out.append(line + (f" Detalles que declara quien vende: {notes}." if notes else ""))
    elif notes:
        out.append(f"Detalles que declara quien vende: {notes}.")
    where = [str(v["meet_place"])] if "meet_place" in v else []
    where += [long_date(str(v["meet_date"]))] if "meet_date" in v else []
    where += [str(v["meet_time"])] if "meet_time" in v else []
    out.append(
        f"Encuentro: {', '.join(where)}." if where else "El lugar y la hora del encuentro los acuerdan entre ustedes."
    )
    out.append(f"Quien compra paga {format_mxn(amount)} con CoDi y el dinero queda guardado. Nadie lo puede mover.")
    out.append(
        f"En el encuentro, quien compra revisa el artículo hasta {v['inspect_minutes']} minutos. "
        "Si todo cuadra, muestra su QR, quien vende lo escanea y recibe su dinero."
    )
    out.append("Si no se ven antes del plazo que marca la app, el dinero regresa completo a quien compra.")
    return tuple(out)


def _renderer(
    category: Category, own: Callable[[Values, str], tuple[str, ...]]
) -> Callable[[Values, str, Mxn], Rendered]:
    def render(v: Values, title: str, amount: Mxn) -> Rendered:
        condition = _condition(v)
        state = f", estado «{condition[0]}»" if condition else ""
        summary = (
            f"{title} por {format_mxn(amount)}{state}. Quien compra lo revisa hasta {v['inspect_minutes']} "
            "minutos en el encuentro antes de mostrar su QR."
        )
        return Rendered(summary, (*own(v, title), *_common(v, category, amount)))

    return render


def _electronics(v: Values, _title: str) -> tuple[str, ...]:
    ident = str(v["imei_or_serial"])
    kind = "IMEI" if len(ident) == 15 and ident.isdigit() else "número de serie"
    out = [f"Quien vende entrega {v['brand']} {v['model']}, con {kind} {ident}."]
    if "battery" in v:
        out.append(f"La batería tiene {v['battery']} % de salud.")
    if "accessories" in v:
        out.append(f"Incluye: {v['accessories']}.")
    out.append("Quien vende declara que el equipo es suyo, que no tiene reporte de robo y que no está bloqueado.")
    return tuple(out)


def _tickets(v: Values, _title: str) -> tuple[str, ...]:
    when = f", el {long_date(str(v['event_date']))}"
    when += f" a las {v['event_time']}" if "event_time" in v else ""
    when += f", {v['seat']}" if "seat" in v else ""
    how = (
        "En el encuentro, quien vende transfiere el boleto a la cuenta de quien compra en la app de la boletera."
        if v["transfer"] == "APP"
        else "En el encuentro, quien vende entrega el boleto impreso."
    )
    return (
        f"Quien vende entrega un boleto para {v['event']}{when}.",
        how,
        "Quien vende declara que el boleto es válido, que no se ha usado y que no se lo vendió a nadie más.",
    )


def _bicycle(v: Values, title: str) -> tuple[str, ...]:
    size = f", talla {v['size']}" if "size" in v else ""
    return (
        f"Quien vende entrega {title}, con número de serie {v['serial']}{size}.",
        "Quien vende declara que la bicicleta es suya y que no tiene reporte de robo.",
    )


def _general(_v: Values, title: str) -> tuple[str, ...]:
    return (f"Quien vende entrega {title}.",)


_ELECTRONICS_FIELDS = (
    FieldSpec("brand", "Marca", "TEXT", True, max_len=30),
    FieldSpec("model", "Modelo", "TEXT", True, max_len=49),
    FieldSpec("imei_or_serial", "IMEI o número de serie", "IMEI_OR_SERIAL", True, help="Marca *#06# para verlo."),
    FieldSpec("battery", "Salud de la batería (%)", "INT", low=0, high=100),
    FieldSpec("accessories", "Qué incluye", "TEXT", max_len=120),
)
_TICKETS_FIELDS = (
    FieldSpec("event", "Evento", "TEXT", True, max_len=72),
    FieldSpec("event_date", "Día del evento", "DATE", True),
    FieldSpec(
        "transfer",
        "Cómo se entrega",
        "CHOICE",
        True,
        options=(("APP", "Transferencia en la app"), ("PRINTED", "Impreso")),
    ),
    FieldSpec("event_time", "Hora del evento", "TIME"),
    FieldSpec("seat", "Asiento o zona", "TEXT", max_len=40),
)
_BICYCLE_FIELDS = (
    FieldSpec("serial", "Número de serie", "SERIAL", True),
    FieldSpec("size", "Talla", "TEXT", max_len=30),
)

TEMPLATES: Mapping[tuple[Category, int], Template] = {
    ("ELECTRONICS", 1): Template(
        "ELECTRONICS",
        1,
        "Electrónica",
        (*_ELECTRONICS_FIELDS, *_common_fields(True)),
        lambda v: f"{v['brand']} {v['model']}",
        _renderer("ELECTRONICS", _electronics),
    ),
    ("TICKETS", 1): Template(
        "TICKETS",
        1,
        "Boletos",
        (*_TICKETS_FIELDS, *_common_fields(False)),
        lambda v: f"Boleto: {v['event']}",
        _renderer("TICKETS", _tickets),
    ),
    ("BICYCLES", 1): Template(
        "BICYCLES", 1, "Bicicleta", (*_BICYCLE_FIELDS, *_common_fields(True)), None, _renderer("BICYCLES", _bicycle)
    ),
    ("GENERAL", 1): Template("GENERAL", 1, "Otra cosa", _common_fields(False), None, _renderer("GENERAL", _general)),
}


def newest(category: Category) -> Template:
    return TEMPLATES[(category, max(v for c, v in TEMPLATES if c == category))]


def draft(
    category: Category, raw: Mapping[str, object], title: object, amount: Mxn, bounds: Bounds
) -> Drafted | FieldErrors:
    """Parse every field, collect every error, build or check the title, then render once."""
    template = newest(category)
    errors: list[tuple[str, str]] = [(k, "UNKNOWN_FIELD") for k in raw if k not in {f.key for f in template.fields}]
    values: dict[str, Value] = {}
    for spec in template.fields:
        value, code = parse_field(spec, raw.get(spec.key), bounds)
        if code is not None:
            errors.append((spec.key, code))
        elif value is not None:
            values[spec.key] = value
    title_error: str | None = None
    built = ""
    if template.title is None:
        text, code = clean_text(title, MAX_TITLE)
        if code is not None or not text:
            title_error = "TITLE_INVALID"
        else:
            built = text
    elif title is not None and not (isinstance(title, str) and not title.strip()):
        title_error = "TITLE_INVALID"
    elif not errors:
        built = template.title(values)
    if errors or title_error is not None:
        return FieldErrors(title_error, tuple(errors))
    rendered = template.render(values, built, amount)
    return Drafted(
        built, Contract(category, template.version, tuple(values.items()), rendered.summary, rendered.clauses)
    )
