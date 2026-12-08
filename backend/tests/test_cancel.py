"""F-18: either party cancels a deal before any CoDi charge exists."""

from collections.abc import Callable

import pytest
from builders import T0, new_deal, step
from test_transition import HOUR, funded

from trato.domain.edges import TRANSITION_EDGES, can_hold_money, public_status
from trato.domain.model import (
    Actor,
    Cancel,
    Cancelled,
    Changed,
    Closed,
    Deal,
    Expired,
    LedgerPost,
    NoOp,
    Notify,
    PartiallySigned,
    Party,
    Propose,
    Proposed,
    Rejected,
    Sign,
    TimerFired,
)


def proposed() -> Deal:
    d, _ = step(new_deal(), Propose(), "SELLER")
    return d


def half_signed(by: Actor) -> Deal:
    d = proposed()
    assert isinstance(d.state, Proposed)
    d, _ = step(d, Sign(d.state.terms_hash), by)
    assert isinstance(d.state, PartiallySigned)
    return d


@pytest.mark.parametrize("actor", ["SELLER", "BUYER"])
def test_either_party_cancels_a_proposal(actor: Party) -> None:
    d, r = step(proposed(), Cancel(), actor, T0 + 5)
    assert isinstance(r, Changed) and d.state == Cancelled(T0 + 5, actor)
    assert r.effects == (Notify("BUYER" if actor == "SELLER" else "SELLER", "CANCELLED"),)


@pytest.mark.parametrize("first", ["SELLER", "BUYER"])
@pytest.mark.parametrize("actor", ["SELLER", "BUYER"])
def test_either_party_cancels_a_partially_signed_deal(first: Party, actor: Party) -> None:
    d, r = step(half_signed(first), Cancel(), actor, T0 + 9)
    assert isinstance(r, Changed) and d.state == Cancelled(T0 + 9, actor)
    assert not any(isinstance(e, LedgerPost) for e in r.effects)


def test_the_system_cannot_cancel() -> None:
    _, r = step(proposed(), Cancel(), "SYSTEM")
    assert isinstance(r, Rejected) and r.code == "WRONG_ACTOR"


@pytest.mark.parametrize("make", [funded])
def test_no_cancel_once_money_is_held(make: Callable[[], Deal]) -> None:
    d = make()
    for actor in ("SELLER", "BUYER"):
        after, r = step(d, Cancel(), actor)
        assert after is d and isinstance(r, Rejected) and r.code == "NOT_ACCEPTED_IN_STATE"


def test_no_cancel_from_draft_or_terminal_states() -> None:
    for d in (new_deal(), step(proposed(), TimerFired("PROPOSAL"), "SYSTEM", T0 + 49 * HOUR)[0]):
        assert isinstance(step(d, Cancel(), "SELLER")[1], Rejected)
    cancelled, _ = step(proposed(), Cancel(), "SELLER")
    r = step(cancelled, Cancel(), "SELLER")[1]
    assert isinstance(r, Rejected) and r.code == "NOT_ACCEPTED_IN_STATE"


def test_timers_after_cancel_do_nothing() -> None:
    cancelled, _ = step(proposed(), Cancel(), "SELLER")
    for timer in ("PROPOSAL", "FUNDING", "MEETUP"):
        assert step(cancelled, TimerFired(timer), "SYSTEM", T0 + 100 * HOUR)[1] == NoOp("STALE_TIMER")


def test_nothing_else_moves_a_cancelled_deal() -> None:
    cancelled, _ = step(proposed(), Cancel(), "SELLER")
    assert isinstance(step(cancelled, Sign("0" * 64), "BUYER")[1], Rejected)
    assert isinstance(step(cancelled, Propose(), "SELLER")[1], Rejected)


def test_cancelled_is_a_public_status_and_is_hideable() -> None:
    s = Cancelled(T0, "BUYER")
    assert public_status(s) == "CANCELLED" and not can_hold_money(s)
    assert not isinstance(s, Closed | Expired)


def test_edges_are_declared() -> None:
    assert ("Proposed", "Cancel", "Cancelled") in TRANSITION_EDGES
    assert ("PartiallySigned", "Cancel", "Cancelled") in TRANSITION_EDGES
    assert ("AwaitingFunds", "Cancel", "Cancelled") in TRANSITION_EDGES
    assert not any(
        e[1] == "Cancel" and e[0] not in ("Proposed", "PartiallySigned", "AwaitingFunds") for e in TRANSITION_EDGES
    )
