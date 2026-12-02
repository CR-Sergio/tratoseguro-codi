"""Domain values <-> JSON-safe dicts for DynamoDB. Tagged by class name; every list decodes to a tuple."""

from __future__ import annotations

import dataclasses
from typing import Any, cast

from trato.domain import ledger, model
from trato.domain.money import Mxn

_CLASSES: dict[str, type] = {
    name: obj
    for module in (model, ledger)
    for name, obj in vars(module).items()
    if isinstance(obj, type) and dataclasses.is_dataclass(obj)
}
_CLASSES["Mxn"] = Mxn


def encode(value: object) -> Any:
    if isinstance(value, Mxn):
        return {"_t": "Mxn", "centavos": value.centavos}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out: dict[str, Any] = {"_t": type(value).__name__}
        for f in dataclasses.fields(value):
            out[f.name] = encode(getattr(value, f.name))
        return out
    if isinstance(value, tuple | list):
        return [encode(v) for v in cast(tuple[object, ...], value)]
    if value is None or isinstance(value, str | int | bool):
        return value
    raise TypeError(f"cannot encode {type(value).__name__}")


def decode(raw: Any) -> Any:
    if isinstance(raw, list):
        return tuple(decode(v) for v in cast(list[Any], raw))
    if isinstance(raw, dict):
        d = cast(dict[str, Any], raw)
        cls = _CLASSES[d["_t"]]
        return cls(**{k: decode(v) for k, v in d.items() if k != "_t"})
    return raw
