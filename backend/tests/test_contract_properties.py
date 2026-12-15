"""F-38 properties: `draft` is total over any JSON value, and what it accepts is stable."""

from dataclasses import replace
from typing import Any

from builders import new_deal, step
from hypothesis import given
from hypothesis import strategies as st

from trato.domain.contract_fields import Bounds, has_link
from trato.domain.model import AwaitingFunds, PartiallySigned, Propose, Proposed, Sign
from trato.domain.money import Mxn
from trato.domain.templates import CATEGORIES, TEMPLATES, Drafted, FieldErrors, draft
from trato.domain.transition import terms_hash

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
        assert not any(has_link(part) for part in (result.title, result.contract.summary, *result.contract.clauses))
        assert all(c.isprintable() or c == "\n" for c in text)


@given(st.sampled_from(CATEGORIES), st.dictionaries(keys, json_values, max_size=8), json_values)
def test_the_stored_hash_is_the_recomputed_hash_in_every_signing_state(
    category: Any, raw: dict[str, Any], title: Any
) -> None:
    made = draft(category, raw, title, Mxn(100), B)
    base = new_deal()
    contract = made.contract if isinstance(made, Drafted) else None
    deal = replace(base, terms=replace(base.terms, contract=contract))
    deal, _ = step(deal, Propose(), "SELLER")
    assert isinstance(deal.state, Proposed) and deal.state.terms_hash == terms_hash(deal)
    deal, _ = step(deal, Sign(terms_hash(deal)), "SELLER")
    assert isinstance(deal.state, PartiallySigned) and deal.state.terms_hash == terms_hash(deal)
    deal, _ = step(deal, Sign(terms_hash(deal)), "BUYER")
    assert isinstance(deal.state, AwaitingFunds) and deal.state.terms_hash == terms_hash(deal)
