"""The dev server plus `POST /dev/lapse/<dealId>`: fires the meetup timer, which EventBridge does in AWS and the
dev server never does, and a meetup window of MEETUP_MS (default 6 s) so it passes while a script waits. Dev only."""

import os
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_server

from trato.handlers import timers

_policy = dev_server.default_policy
dev_server.default_policy = lambda hour_ms=0, max_amount=None: replace(
    _policy(hour_ms, max_amount) if hour_ms else _policy(max_amount=max_amount),
    meetup_ttl_ms=int(os.environ.get("MEETUP_MS", "6000")),
)
original = dev_server.Handler.do_POST


def do_post(self: dev_server.Handler) -> None:
    if self.path.startswith("/dev/lapse/"):
        deal_id = self.path.removeprefix("/dev/lapse/")
        result = timers.handler({"timer": "MEETUP", "dealId": deal_id})
        self.dev.drain(deal_id)
        self._json(200, result)
        return
    original(self)


dev_server.Handler.do_POST = do_post
dev_server.main()
