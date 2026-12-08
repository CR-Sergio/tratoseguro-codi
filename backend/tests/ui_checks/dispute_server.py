"""The dev server with the dispute windows set from the environment (MEETUP_MS, ANSWER_MS, DECISION_MS), plus two
dev-only routes the browser checks need: `POST /dev/rule/<dealId>?outcome=RELEASE|REFUND&note=...` (the mediator's
ruling, whose screens are F-32) and `POST /dev/dispute-lapse/<dealId>` (fires the DISPUTE timer, which EventBridge
does in AWS)."""

import os
import sys
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_server

from trato.domain.dispute_model import DisputeRules
from trato.domain.model import Rule
from trato.handlers import timers, wiring
from trato.service import apply

_policy = dev_server.default_policy


def _short(hour_ms: int = 0, max_amount: object = None):
    base = _policy(hour_ms, max_amount) if hour_ms else _policy(max_amount=max_amount)  # type: ignore[arg-type]
    return replace(
        base,
        meetup_ttl_ms=int(os.environ.get("MEETUP_MS", "600000")),
        disputes=DisputeRules(
            int(os.environ.get("ANSWER_MS", "300000")), int(os.environ.get("DECISION_MS", "600000")), 3
        ),
    )


dev_server.default_policy = _short
_init = dev_server.Dev.__init__


def _init_with_a_mediator(self: dev_server.Dev) -> None:
    """The party route answers DISPUTES_OFF while nobody is on the mediator list, so list a stand-in."""
    _init(self)
    wiring.get().mediators = {"m" * 22: frozenset({"c" * 22})}


dev_server.Dev.__init__ = _init_with_a_mediator
original = dev_server.Handler.do_POST


def do_post(self: dev_server.Handler) -> None:
    target = urlsplit(self.path)
    if target.path.startswith("/dev/dispute-lapse/"):
        deal_id = target.path.removeprefix("/dev/dispute-lapse/")
        result = timers.handler({"timer": "DISPUTE", "dealId": deal_id})
        self.dev.drain(deal_id)
        self._json(200, {"result": str(result)})
        return
    if target.path.startswith("/dev/rule/"):
        deal_id = target.path.removeprefix("/dev/rule/")
        query = dict(parse_qsl(target.query))
        r = apply(
            self.dev.store,
            deal_id,
            Rule("RELEASE" if query["outcome"] == "RELEASE" else "REFUND", "dev-mediator", query["note"]),
            "MEDIATOR",
            wiring.get().now_ms(),
        )
        self.dev.drain(deal_id)
        self._json(200, {"result": type(r).__name__})
        return
    original(self)


dev_server.Handler.do_POST = do_post
dev_server.main()
