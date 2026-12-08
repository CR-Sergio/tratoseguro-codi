"""The dispute types of docs/design/disputes.md. model.py re-exports them, so the codec finds them there."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from trato.domain.money import Mxn

if TYPE_CHECKING:
    from trato.domain.model import Party, PayoutLeg

Outcome = Literal["RELEASE", "REFUND"]


@dataclass(frozen=True, slots=True)
class DisputeRules:
    answer_ms: int  # the buyer's time to answer before a release can go against them
    decision_ms: int  # decide_by = max(meetup_deadline, opened_at + decision_ms)
    max_entries: int  # per party, the opening included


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
