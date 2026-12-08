"""EventBridge Scheduler target. A timer only names its kind; the deal's own deadline decides,
so a late or repeated timer is a NoOp(STALE_TIMER)."""

from __future__ import annotations

from typing import Any

from trato.domain.model import TimerFired, TimerKind
from trato.handlers import wiring
from trato.service import apply

_KINDS: dict[str, TimerKind] = {"PROPOSAL": "PROPOSAL", "FUNDING": "FUNDING", "MEETUP": "MEETUP", "DISPUTE": "DISPUTE"}


def handler(event: dict[str, Any], _context: object = None) -> dict[str, str]:
    deps = wiring.get()
    timer = _KINDS.get(str(event.get("timer")))
    if timer is None:
        return {"result": "unknown timer"}
    result = apply(deps.store, str(event["dealId"]), TimerFired(timer), "SYSTEM", deps.now_ms())
    return {"result": type(result).__name__}
