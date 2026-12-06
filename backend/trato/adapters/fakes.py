"""In-memory PeyPort and SchedulerPort for tests and the local simulator. No network."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field

from trato.adapters.webhooks import sign
from trato.domain.model import TimerKind
from trato.domain.money import Mxn, to_decimal_string
from trato.ports import CreatedQr, Mail, PeyTransaction, PhotoUnknown


@dataclass
class FakePey:
    """Behaves like pey: a QR can be paid more than once, each payment is its own transaction."""

    webhook_secret: str
    qrs: dict[str, Mxn] = field(default_factory=dict[str, Mxn])
    transactions: dict[str, PeyTransaction] = field(default_factory=dict[str, PeyTransaction])
    created: list[dict[str, str]] = field(default_factory=list[dict[str, str]])

    def create_qr(self, amount: Mxn, concept: str, expiration_s: int, metadata: dict[str, str]) -> CreatedQr:
        qr_id = f"qr{len(self.qrs) + 1:08d}"
        self.qrs[qr_id] = amount
        self.created.append(metadata)
        return CreatedQr(qr_id, f"codi://{qr_id}", None)

    def get_transaction(self, transaction_id: str) -> PeyTransaction:
        return self.transactions[transaction_id]

    def pay(self, qr_id: str, now_s: int, amount: Mxn | None = None) -> tuple[dict[str, str], bytes]:
        """A buyer pays the QR from their bank app. Returns the signed webhook pey would POST."""
        paid = self.qrs[qr_id] if amount is None else amount
        tx_id = f"tx{len(self.transactions) + 1:08d}"
        self.transactions[tx_id] = PeyTransaction(tx_id, "PAID", paid, qr_id)
        body = json.dumps(
            {
                "type": "codi.qr.payment_received",
                "amount": float(to_decimal_string(paid)),
                "codiQrId": qr_id,
                "transactionId": tx_id,
                "datePaid": now_s,
            }
        ).encode()
        webhook_id = f"msg_{tx_id}"
        headers = {
            "webhook-id": webhook_id,
            "webhook-timestamp": str(now_s),
            "webhook-signature": sign(self.webhook_secret, webhook_id, now_s, body),
        }
        return headers, body


@dataclass
class FakeScheduler:
    """Behaves like EventBridge Scheduler: a one-shot at() that is not in the future is a ValidationException."""

    now_ms: Callable[[], int]
    scheduled: dict[str, tuple[int, str, TimerKind]] = field(default_factory=dict[str, tuple[int, str, TimerKind]])

    def schedule(self, name: str, at_ms: int, deal_id: str, timer: TimerKind) -> None:
        if at_ms <= self.now_ms():
            raise ValueError(f"ValidationException: at({at_ms}) for {name} is in the past")
        self.scheduled.setdefault(name, (at_ms, deal_id, timer))


@dataclass
class FakeMailer:
    """Keeps every message. Tests and the dev server read the code from here; nothing leaves the process."""

    sent: list[Mail] = field(default_factory=list[Mail])
    on_send: Callable[[Mail], None] | None = None

    def send(self, mail: Mail) -> None:
        self.sent.append(mail)
        if self.on_send is not None:
            self.on_send(mail)

    def last_code(self, to: str) -> str:
        return next(m.code for m in reversed(self.sent) if m.to == to and m.code)


@dataclass
class FakePhotoStore:
    """In memory. `url` points at the dev server's `GET /dev/photos/<sha256>`."""

    pending: dict[str, bytes] = field(default_factory=dict[str, bytes])
    sealed: dict[str, bytes] = field(default_factory=dict[str, bytes])

    def put_pending(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        self.pending[sha] = data
        return sha

    def seal(self, sha256s: tuple[str, ...]) -> None:
        if any(sha not in self.pending for sha in sha256s):
            raise PhotoUnknown(sha256s)
        for sha in sha256s:
            self.sealed[sha] = self.pending[sha]  # stays pending until `release`: the create may still fail

    def release(self, sha256s: tuple[str, ...]) -> None:
        for sha in sha256s:
            self.pending.pop(sha, None)  # sealed once: seeing a hash is not owning it

    def url(self, sha256: str) -> str:
        return f"/dev/photos/{sha256}"
