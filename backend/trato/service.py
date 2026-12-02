"""The one write path: load, run the pure transition, commit atomically, retry on a version race."""

from __future__ import annotations

from dataclasses import dataclass

from trato.adapters.store import DealStore, Duplicate, VersionConflict
from trato.domain.model import Actor, Changed, Ctx, Deal, DealInput, NoOp, Rejected
from trato.domain.transition import transition

MAX_ATTEMPTS = 4


@dataclass(frozen=True, slots=True)
class Applied:
    deal: Deal
    event: str


@dataclass(frozen=True, slots=True)
class NotFound:
    deal_id: str


Outcome = Applied | NoOp | Rejected | NotFound


def apply(
    store: DealStore, deal_id: str, inp: DealInput, actor: Actor, now_ms: int, dedupe: tuple[str, ...] = ()
) -> Outcome:
    for _ in range(MAX_ATTEMPTS):
        loaded = store.load(deal_id)
        if loaded is None:
            return NotFound(deal_id)
        deal, _tokens = loaded
        result = transition(deal, inp, Ctx(now_ms, actor))
        if not isinstance(result, Changed):
            return result
        try:
            after = store.commit(deal, result, type(inp).__name__, actor, now_ms, dedupe)
        except Duplicate:
            return NoOp("DUPLICATE_FACT")
        except VersionConflict:
            continue
        return Applied(after, result.event)
    raise VersionConflict(f"{deal_id}: {MAX_ATTEMPTS} attempts lost the version race")
