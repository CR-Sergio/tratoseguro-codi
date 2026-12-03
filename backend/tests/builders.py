from dataclasses import replace

from trato.domain.model import (
    Actor,
    Changed,
    Ctx,
    Deal,
    DealInput,
    Draft,
    Terms,
    Transition,
)
from trato.domain.money import parse_mxn
from trato.domain.transition import transition
from trato.handlers.wiring import default_policy

DEAL_ID = "0" * 31 + "1"
T0 = 1_765_000_000_000


def new_deal(amount: str = "1500.00") -> Deal:
    return Deal(DEAL_ID, 0, T0, Terms("Bici rodada 29", parse_mxn(amount), "IN_PERSON_QR"), default_policy(), Draft())


def step(deal: Deal, inp: DealInput, actor: Actor, now: int = T0) -> tuple[Deal, Transition]:
    """Apply one input like the store does: bump the version only on Changed."""
    result = transition(deal, inp, Ctx(now, actor))
    if isinstance(result, Changed):
        return replace(deal, state=result.next, version=deal.version + 1), result
    return deal, result
