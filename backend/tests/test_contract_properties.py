"""F-38 properties: `draft` is total over any JSON value, and what it accepts is stable."""

from typing import Any

from hypothesis import given
from hypothesis import strategies as st

from trato.domain.contract_fields import Bounds
from trato.domain.money import Mxn
from trato.domain.templates import CATEGORIES, TEMPLATES, Drafted, FieldErrors, draft

B = Bounds("2026-12-08", "2026-12-11")
json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False) | st.text(),
    lambda inner: st.lists(inner, max_size=3) | st.dictionaries(st.text(max_size=12), inner, max_size=3),
    max_leaves=8,
)
keys = st.sampled_from([f.key for t in TEMPLATES.values() for f in t.fields] + ["zzz"])


@given(st.sampled_from(CATEGORIES), st.dictionaries(keys, json_values, max_size=8), json_values)
def test_draft_never_raises_on_any_json_value(category: Any, raw: dict[str, Any], title: Any) -> None:
    result = draft(category, raw, title, Mxn(100), B)
    assert isinstance(result, Drafted | FieldErrors)
    if isinstance(result, FieldErrors):
        assert result.title is not None or result.fields


@given(st.sampled_from(CATEGORIES), st.dictionaries(keys, json_values, max_size=8), json_values)
def test_a_drafted_contract_has_no_link_and_no_control_character(
    category: Any, raw: dict[str, Any], title: Any
) -> None:
    result = draft(category, raw, title, Mxn(100), B)
    if isinstance(result, Drafted):
        text = "\n".join((result.title, result.contract.summary, *result.contract.clauses))
        assert "://" not in text and "www." not in text.lower() and "http" not in text.lower()
        assert all(c.isprintable() or c == "\n" for c in text)
