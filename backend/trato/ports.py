"""Everything outside the process, behind a port. Tests use the fakes in trato.adapters.fakes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from trato.domain.model import PayoutLeg, TimerKind
from trato.domain.money import Mxn

PEY_MIN_QR_S = 360  # pey stretches a shorter QR expiration to this


@dataclass(frozen=True, slots=True)
class CreatedQr:
    qr_id: str
    qr_string: str
    qr_image: str | None


@dataclass(frozen=True, slots=True)
class PeyTransaction:
    id: str
    status: Literal["PENDING", "PAID"]
    amount: Mxn
    payable_id: str | None


class PeyPort(Protocol):
    """pey only collects money. It has no idempotency keys, payouts, refunds or holds."""

    def create_qr(self, amount: Mxn, concept: str, expiration_s: int, metadata: dict[str, str]) -> CreatedQr: ...

    def get_transaction(self, transaction_id: str) -> PeyTransaction: ...


class PayoutPort(Protocol):
    """Model C: the release is simulated. Returns the payout id once the (simulated) SPEI left."""

    def pay(self, deal_id: str, leg: PayoutLeg) -> str: ...


class SchedulerPort(Protocol):
    """One-shot timers. Must be idempotent by name: scheduling the same name twice is a no-op."""

    def schedule(self, name: str, at_ms: int, deal_id: str, timer: TimerKind) -> None: ...


@dataclass(frozen=True, slots=True)
class Mail:
    """One plain-text email. `code` is the six digits inside it, if any, kept apart so tests and the dev server can
    read it."""

    to: str
    subject: str
    body: str
    code: str = ""


class Mailer(Protocol):
    def send(self, mail: Mail) -> None: ...


class PhotoUnknown(Exception):
    """A deal named a photo that was never uploaded (or whose pending copy has already expired)."""


class PhotoStore(Protocol):
    """Private photos of the item. Content-addressed: the key is the SHA-256 of the bytes."""

    def put_pending(self, data: bytes) -> str: ...

    def seal(self, sha256s: tuple[str, ...]) -> None:
        """Copy each pending photo to its permanent place. Raises PhotoUnknown, changing nothing, if any is missing."""
        ...

    def release(self, sha256s: tuple[str, ...]) -> None:
        """Delete the pending copies once the deal that sealed them is stored: a hash is sealed by one deal only."""
        ...

    def url(self, sha256: str) -> str:
        """A link to a sealed photo that stops working after 10 minutes."""
        ...
