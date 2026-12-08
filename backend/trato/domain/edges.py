"""The state machine as data. A property test checks every Changed result is one of these edges,
so a new edge needs a line here (and in docs/hackathon/ARCHITECTURE.md) before it can ship."""

from __future__ import annotations

from typing import assert_never

from trato.domain.model import (
    AwaitingFunds,
    Cancelled,
    Closed,
    DealState,
    Disputed,
    Draft,
    Expired,
    FundedInPerson,
    PartiallySigned,
    Proposed,
    Settling,
)

TRANSITION_EDGES: frozenset[tuple[str, str, str]] = frozenset(
    {
        ("Draft", "Propose", "Proposed"),
        ("Proposed", "Sign", "PartiallySigned"),
        ("Proposed", "TimerFired", "Expired"),
        ("Proposed", "Cancel", "Cancelled"),
        ("PartiallySigned", "Sign", "AwaitingFunds"),
        ("PartiallySigned", "TimerFired", "Expired"),
        ("PartiallySigned", "Cancel", "Cancelled"),
        ("AwaitingFunds", "Cancel", "Cancelled"),
        ("AwaitingFunds", "ChargeIssued", "AwaitingFunds"),
        ("AwaitingFunds", "ChargeSettled", "AwaitingFunds"),
        ("AwaitingFunds", "ChargeSettled", "FundedInPerson"),
        ("AwaitingFunds", "TimerFired", "Expired"),
        ("AwaitingFunds", "TimerFired", "Settling"),
        ("FundedInPerson", "IssueHandoverPass", "FundedInPerson"),
        ("FundedInPerson", "ConfirmHandover", "Settling"),
        ("FundedInPerson", "TimerFired", "Settling"),
        ("Settling", "PayoutConfirmed", "Settling"),
        ("Settling", "PayoutConfirmed", "Closed"),
        ("FundedInPerson", "OpenDispute", "Disputed"),
        ("Disputed", "AddEvidence", "Disputed"),
        ("Disputed", "Rule", "Settling"),
        ("Disputed", "TimerFired", "Settling"),
        ("Disputed", "IssueHandoverPass", "Disputed"),
        ("Disputed", "ConfirmHandover", "Settling"),
        ("Disputed", "ChargeSettled", "Disputed"),
        ("Disputed", "PayoutConfirmed", "Disputed"),
        ("FundedInPerson", "ChargeSettled", "FundedInPerson"),
        ("Settling", "ChargeSettled", "Settling"),
        ("Closed", "ChargeSettled", "Closed"),
        ("Expired", "ChargeSettled", "Expired"),
        ("Cancelled", "ChargeSettled", "Cancelled"),
        ("FundedInPerson", "PayoutConfirmed", "FundedInPerson"),
        ("Closed", "PayoutConfirmed", "Closed"),
        ("Expired", "PayoutConfirmed", "Expired"),
        ("Cancelled", "PayoutConfirmed", "Cancelled"),
    }
)


def public_status(s: DealState) -> str:
    """The API speaks the SRS words."""
    match s:
        case Draft():
            return "CREATED"
        case Proposed() | PartiallySigned():
            return "PROPOSED"
        case AwaitingFunds():
            return "SIGNED"
        case FundedInPerson():
            return "FUNDED"
        case Disputed():
            return "DISPUTED"
        case Settling():
            return "RELEASING" if s.settlement.to_seller.centavos > 0 else "REFUNDING"
        case Closed():
            return "RELEASED" if s.settlement.to_seller.centavos > 0 else "REFUNDED"
        case Expired():
            return "EXPIRED"
        case Cancelled():
            return "CANCELLED"
        case _:
            assert_never(s)


def can_hold_money(s: DealState) -> bool:
    """True while funds may be in custody or on their way, or a late-funds refund is unconfirmed. One `match`
    over every state, so a new state fails pyright here instead of becoming hideable by accident."""
    match s:
        case AwaitingFunds() | FundedInPerson() | Disputed() | Settling():
            return True
        case Closed() | Expired() | Cancelled():
            return bool(s.refunding)
        case Draft() | Proposed() | PartiallySigned():
            return False
        case _:
            assert_never(s)
