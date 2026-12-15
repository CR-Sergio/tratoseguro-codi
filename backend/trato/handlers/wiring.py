"""Composition root. Lambdas build real adapters from env; tests call use() with fakes."""

from __future__ import annotations

import os
import secrets
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from trato.adapters.accounts import AccountStore
from trato.adapters.email_accounts import EmailStore
from trato.adapters.fakes import FakeMailer, FakePhotoStore
from trato.adapters.store import DealStore
from trato.config import CODI_MAX, parse_max_amount, parse_mediators
from trato.domain.model import DisputeRules, Policy
from trato.domain.money import Mxn, parse_mxn
from trato.ports import Mailer, PayoutPort, PeyPort, PhotoStore, SchedulerPort

HOUR_MS = 3_600_000


def default_policy(hour_ms: int = HOUR_MS, max_amount: Mxn | None = None, disputes: bool = True) -> Policy:
    """DEMO_HOUR_MS shrinks hours to minutes for the live demo; the policy is frozen per deal. With `disputes` off
    (no mediator is configured) the deal is signed without dispute rules, for its whole life."""
    return Policy(
        max_amount=max_amount if max_amount is not None else parse_mxn(CODI_MAX),
        proposal_ttl_ms=48 * hour_ms,
        funding_ttl_ms=24 * hour_ms,
        meetup_ttl_ms=72 * hour_ms,
        qr_expiration_s=max(360, 24 * hour_ms // 1000),
        disputes=DisputeRules(answer_ms=24 * hour_ms, decision_ms=48 * hour_ms, max_entries=3) if disputes else None,
    )


@dataclass
class Deps:
    store: DealStore
    pey: PeyPort
    payout: PayoutPort
    scheduler: SchedulerPort
    webhook_secret: str
    policy: Policy
    now_ms: Callable[[], int] = field(default=lambda: int(time.time() * 1000))
    new_id: Callable[[], str] = field(default=lambda: uuid.uuid4().hex)
    new_token: Callable[[], str] = field(default=lambda: secrets.token_urlsafe(24))
    web_origin: str = "http://localhost:8787"  # passkeys: the relying party ID is its host, the origin must match
    mailer: Mailer = field(default_factory=FakeMailer)  # get() swaps in SesMailer; tests keep the fake
    photos: PhotoStore = field(default_factory=FakePhotoStore)  # get() swaps in S3PhotoStore
    mediators: dict[str, frozenset[str]] = field(
        default_factory=dict
    )  # account id to its pinned passkeys; a deploy sets them
    accounts: AccountStore = field(init=False)
    email: EmailStore = field(init=False)

    def __post_init__(self) -> None:
        self.accounts = AccountStore(self.store.table, self.store.db)
        self.email = EmailStore(self.store.table, self.store.db)


_deps: Deps | None = None


def use(deps: Deps | None) -> None:
    global _deps
    _deps = deps


def get() -> Deps:
    global _deps
    if _deps is None:
        from trato.adapters.aws import EventBridgeScheduler, SimulatedPayout, load_pey_secret
        from trato.adapters.mailer import SesMailer
        from trato.adapters.pey_http import PeyHttp
        from trato.adapters.photos import S3PhotoStore

        pey_secret = load_pey_secret(os.environ["PEY_SECRET_NAME"])  # fails loudly with the fix if missing
        mediators = parse_mediators(os.environ.get("MEDIATOR_ACCOUNT_IDS"))
        _deps = Deps(
            store=DealStore(os.environ["TABLE_NAME"]),
            pey=PeyHttp(pey_secret.api_key),
            payout=SimulatedPayout(),
            scheduler=EventBridgeScheduler(  # only the outbox Lambda schedules, so only it gets the ARNs
                os.environ["SCHEDULE_GROUP"],
                os.environ.get("TIMERS_FUNCTION_ARN", ""),
                os.environ.get("SCHEDULER_ROLE_ARN", ""),
            ),
            webhook_secret=pey_secret.webhook_secret,
            policy=default_policy(
                int(os.environ.get("DEMO_HOUR_MS", str(HOUR_MS))),
                parse_max_amount(os.environ.get("MAX_AMOUNT_MXN")),
                disputes=bool(mediators),
            ),
            mediators=mediators,
            web_origin=os.environ.get("WEB_ORIGIN", "").rstrip("/"),
            mailer=SesMailer(os.environ.get("MAIL_FROM", "")),
            photos=S3PhotoStore(os.environ.get("PHOTOS_BUCKET", "")),  # only the API Lambda holds the bucket
        )
    return _deps
