"""Deal types for the hackathon slice (in-person delivery). Source: docs/design/deals-domain.md.

The union makes these impossible: funding with one signature (AwaitingFunds holds two), a release
without a handover pass (ConfirmHandover needs pass_hash), a second release (Settling holds the
pending payouts and Closed accepts none).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trato.domain.ledger import LedgerTx
from trato.domain.money import Mxn

Party = Literal["BUYER", "SELLER"]
Actor = Literal["BUYER", "SELLER", "SYSTEM", "MEDIATOR"]
TimerKind = Literal["PROPOSAL", "FUNDING", "MEETUP", "DISPUTE"]
Outcome = Literal["RELEASE", "REFUND"]
SettlementReason = Literal[
    "HANDOVER_CONFIRMED", "FUNDING_LAPSED_PARTIAL", "MEETUP_DEADLINE_MISSED", "DISPUTE_RULING", "DISPUTE_LAPSED"
]
# fmt: off
NotifyTemplate = Literal[
    "PROPOSED", "FUNDING_REQUESTED", "FUNDED", "RELEASED", "REFUNDED", "EXPIRED", "LATE_FUNDS", "CANCELLED",
    "DISPUTE_OPENED", "DISPUTE_EVIDENCE", "RULED_RELEASE", "RULED_REFUND", "DISPUTE_LAPSED",
]
# fmt: on


@dataclass(frozen=True, slots=True)
class DisputeRules:
    answer_ms: int  # the buyer's time to answer before a release can go against them
    decision_ms: int  # decide_by = max(meetup_deadline, opened_at + decision_ms)
    max_entries: int  # per party, the opening included


@dataclass(frozen=True, slots=True)
class Policy:
    """Frozen into the deal when it is created. Limits and windows are never literals in transitions."""

    max_amount: Mxn
    proposal_ttl_ms: int
    funding_ttl_ms: int
    meetup_ttl_ms: int
    qr_expiration_s: int  # pey minimum is 360
    disputes: DisputeRules | None = None  # None: signed before disputes existed


@dataclass(frozen=True, slots=True)
class Terms:
    title: str
    amount: Mxn
    delivery: Literal["IN_PERSON_QR"]
    photos: tuple[str, ...] = ()  # SHA-256 hex of each photo of the item, in the order the seller chose


@dataclass(frozen=True, slots=True)
class Signature:
    party: Party
    terms_hash: str
    at: int


@dataclass(frozen=True, slots=True)
class Charge:
    qr_id: str  # pey codiQrId (IDC)
    qr_string: str
    expires_at: int


@dataclass(frozen=True, slots=True)
class PayoutLeg:
    payout_id: str
    to: Party
    amount: Mxn


@dataclass(frozen=True, slots=True)
class Settlement:
    to_seller: Mxn
    to_buyer: Mxn
    fee: Mxn
    reason: SettlementReason
    ruling: Ruling | None = None

    def __post_init__(self) -> None:
        """A ruling exists exactly when the reason is DISPUTE_RULING, and its outcome matches who is paid."""
        if (self.reason == "DISPUTE_RULING") != (self.ruling is not None):
            raise ValueError("a settlement carries a ruling exactly when its reason is DISPUTE_RULING")
        if self.ruling is not None:
            paid_seller, paid_buyer = self.to_seller.centavos > 0, self.to_buyer.centavos > 0
            if (paid_seller, paid_buyer) != (self.ruling.outcome == "RELEASE", self.ruling.outcome == "REFUND"):
                raise ValueError("the ruling outcome does not match the amounts")


# ---- states ----
@dataclass(frozen=True, slots=True)
class Draft:
    pass


@dataclass(frozen=True, slots=True)
class Proposed:
    terms_hash: str
    expires_at: int


@dataclass(frozen=True, slots=True)
class PartiallySigned:
    terms_hash: str
    expires_at: int
    first: Signature


@dataclass(frozen=True, slots=True)
class AwaitingFunds:
    terms_hash: str
    signatures: tuple[Signature, Signature]
    due: Mxn
    received: Mxn
    funding_deadline: int
    charge: Charge | None
    credited: tuple[str, ...]  # pey transactionIds already in the ledger


@dataclass(frozen=True, slots=True)
class FundedInPerson:
    funded: Mxn
    meetup_deadline: int
    pass_hash: str | None  # sha256 of the buyer's one-time handover pass
    credited: tuple[str, ...]
    refunding: tuple[PayoutLeg, ...] = ()  # late-funds refund legs not yet confirmed


@dataclass(frozen=True, slots=True)
class EvidenceRef:
    by: Party
    digest: str  # sha256 of the canonical JSON of the statement and the photos


@dataclass(frozen=True, slots=True)
class Disputed:
    funded: Mxn
    opened_at: int
    answer_by: int
    decide_by: int
    entries: tuple[EvidenceRef, ...]  # entries[0] is the seller's opening
    pass_hash: str | None  # carried from FundedInPerson
    credited: tuple[str, ...]
    refunding: tuple[PayoutLeg, ...] = ()


@dataclass(frozen=True, slots=True)
class Ruling:
    outcome: Outcome
    mediator: str  # account id, shown in the ops report and never to the parties
    note: str
    at: int


@dataclass(frozen=True, slots=True)
class Settling:
    settlement: Settlement
    pending: tuple[PayoutLeg, ...]
    credited: tuple[str, ...]
    refunding: tuple[PayoutLeg, ...] = ()


@dataclass(frozen=True, slots=True)
class Closed:
    settlement: Settlement
    closed_at: int
    credited: tuple[str, ...]
    refunding: tuple[PayoutLeg, ...] = ()


@dataclass(frozen=True, slots=True)
class Expired:
    at: int
    credited: tuple[str, ...]
    refunding: tuple[PayoutLeg, ...] = ()


@dataclass(frozen=True, slots=True)
class Cancelled:
    at: int
    by: Party
    credited: tuple[str, ...] = ()
    refunding: tuple[PayoutLeg, ...] = ()


DealState = (
    Draft
    | Proposed
    | PartiallySigned
    | AwaitingFunds
    | FundedInPerson
    | Disputed
    | Settling
    | Closed
    | Expired
    | Cancelled
)


@dataclass(frozen=True, slots=True)
class Deal:
    id: str
    version: int
    created_at: int
    terms: Terms
    policy: Policy
    state: DealState


@dataclass(frozen=True, slots=True)
class Propose:
    pass


@dataclass(frozen=True, slots=True)
class Sign:
    terms_hash: str


@dataclass(frozen=True, slots=True)
class Cancel:
    pass


@dataclass(frozen=True, slots=True)
class ChargeIssued:
    charge: Charge
    qr_image: str | None


@dataclass(frozen=True, slots=True)
class ChargeSettled:
    """A pey payment that was signature-verified AND re-checked with GET /transaction/{id}."""

    transaction_id: str
    qr_id: str
    amount: Mxn


@dataclass(frozen=True, slots=True)
class IssueHandoverPass:
    token_hash: str


@dataclass(frozen=True, slots=True)
class ConfirmHandover:
    token: str


@dataclass(frozen=True, slots=True)
class PayoutConfirmed:
    payout_id: str


@dataclass(frozen=True, slots=True)
class OpenDispute:
    statement: str
    photos: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AddEvidence:
    statement: str
    photos: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Rule:
    outcome: Outcome
    mediator: str
    note: str


@dataclass(frozen=True, slots=True)
class TimerFired:
    timer: TimerKind  # carries no deadline: the state's own deadline decides


DealInput = (
    Propose
    | Sign
    | Cancel
    | ChargeIssued
    | ChargeSettled
    | IssueHandoverPass
    | ConfirmHandover
    | PayoutConfirmed
    | OpenDispute
    | AddEvidence
    | Rule
    | TimerFired
)


# ---- effects ----
@dataclass(frozen=True, slots=True)
class LedgerPost:
    tx: LedgerTx


@dataclass(frozen=True, slots=True)
class IndexCharge:
    qr_id: str
    qr_image: str | None


@dataclass(frozen=True, slots=True)
class FileEvidence:
    by: Party
    statement: str
    photos: tuple[str, ...]
    at: int


@dataclass(frozen=True, slots=True)
class IndexDispute:
    opened_at: int


@dataclass(frozen=True, slots=True)
class RequestCodiCharge:
    amount: Mxn
    concept: str
    expires_in_s: int


@dataclass(frozen=True, slots=True)
class ScheduleTimer:
    timer: TimerKind
    at: int


@dataclass(frozen=True, slots=True)
class RequestPayout:
    leg: PayoutLeg


@dataclass(frozen=True, slots=True)
class Notify:
    to: Party
    template: NotifyTemplate


InTxEffect = (
    LedgerPost | IndexCharge | FileEvidence | IndexDispute
)  # written in the same DynamoDB transaction as the state
OutboxEffect = RequestCodiCharge | ScheduleTimer | RequestPayout | Notify  # written as OUTBOX# items
Effect = InTxEffect | OutboxEffect


@dataclass(frozen=True, slots=True)
class Ctx:
    now: int  # epoch ms, read by the adapter, never by domain/
    actor: Actor


@dataclass(frozen=True, slots=True)
class Changed:
    next: DealState
    event: str
    effects: tuple[Effect, ...]


@dataclass(frozen=True, slots=True)
class NoOp:
    why: Literal["STALE_TIMER", "DUPLICATE_FACT"]


RejectCode = Literal[
    "NOT_ACCEPTED_IN_STATE",
    "WRONG_ACTOR",
    "AMOUNT_OVER_LIMIT",
    "TERMS_CHANGED",
    "UNKNOWN_CHARGE",
    "NO_HANDOVER_PASS",
    "BAD_HANDOVER_PASS",
    "HAS_FUNDS",
    "DISPUTES_OFF",
    "MEETUP_OVER",
    "EVIDENCE_LIMIT",
    "AWAITING_ANSWER",
    "DISPUTE_OVER",
]


@dataclass(frozen=True, slots=True)
class Rejected:
    code: RejectCode
    detail: str


Transition = Changed | NoOp | Rejected
